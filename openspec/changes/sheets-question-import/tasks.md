# Tasks：Google 試算表串接與學習單題目匯入

> 規格見 `specs/`，做法見 `design.md`（以 D1～D16 標示）。每個任務的驗證方式寫在該任務中。所有測試以 `python manage.py test --settings=buzzer.settings_test` 執行，不連網、不使用真實憑證。

## 1. 準備與設定（app-foundation）

- [x] 1.1 在本 worktree 建立 `.venv`，於 `requirements.txt` 加入 `cryptography`（鎖定確切版本，連同其相依套件）並安裝。驗證：`python -c "from cryptography.hazmat.primitives.ciphers.aead import AESGCM"` 成功；原有測試全數通過。
- [x] 1.2 擴充 `buzzer/config.py`（design D2）：三個 Google 設定的成組規則（全空＝未設定；部分填寫或格式不符時列出名稱與規則），`Config` 增加對應欄位與 `google_configured`；`settings.py` 設定 `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_TOKEN_ENCRYPTION_KEY`、`GOOGLE_CONFIGURED`。驗證：單元測試涵蓋 `app-foundation` 的「Google 串接設定全部留空」「只填部分」「加密金鑰長度不符」，並斷言錯誤訊息不含任何設定值。
- [x] 1.3 `settings_test.py` 在執行時隨機產生三個 Google 設定，並設 `GOOGLE_ALLOW_NETWORK = False`；`.env.example` 加入三個名稱、規則與金鑰產生指令，值留空。驗證：沒有 `.env` 時測試可執行；`.env.example` 每個 `KEY=` 後都沒有值。
- [x] 1.4 建立 app `google_sheets` 與 `questions`（design D1），加入 `INSTALLED_APPS`；把「題目管理」的 view 從 `core` 移到 `questions`，網址名稱維持 `teacher_questions`。驗證：change 1 的選單與權限測試全數通過。

## 2. Google 串接基礎（google-sheets-integration）

- [x] 2.1 實作 `google_sheets/crypto.py` 的 TokenCipher（design D4）。驗證：測試加解密往返、每次密文不同、竄改或換金鑰時解密失敗。
- [x] 2.2 實作 `google_sheets/http.py`（design D5）：`urllib`、15 秒逾時、`GoogleHttpError`、`GOOGLE_ALLOW_NETWORK` 安全閥；`google_sheets/errors.py` 的錯誤對應與訊息表。驗證：以替換的 `urlopen` 測試逾時、網路錯誤與 401／403（讀／寫）／404／429／400 `FAILED_PRECONDITION`／5xx 的對應，訊息文字與 spec 表格相同；未替換時呼叫會丟出例外。
- [x] 2.3 實作 `google_sheets/links.py` 的 `parse_sheet_link`（design D6、spec「試算表連結驗證」）。驗證：測試空白、超長、http、其他主機、Google 文件連結、`/u/1/d/`、`?gid=`、`#gid=`、`?usp=sharing`、gid 格式錯誤。
- [x] 2.4 實作 `google_sheets/grid.py`（A1 工具、合併格正規化、GridSnapshot 序列化）。驗證：測試 A↔1、AZ↔52、合併格內任一格正規化為左上角。
- [x] 2.5 實作 `google_sheets/oauth.py` 與 `gateway.py`（design D3、D6、D7、D12）：授權網址（PKCE S256、state、scope）、交換授權碼、延續、撤銷、取得 email；Sheets 的 6 個呼叫。驗證：HTTP 轉接器測試以虛構 JSON 回應檢查請求網址、`fields`、標頭、`timeout=15` 與回應解析（使用範圍、合併、隱藏列欄、公式錯誤、metadata）。
- [x] 2.6 實作 `google_sheets/codec.py`（design D7、D12）：encode、decode（含 `RESTORED_CELL_MISSING`、`RESTORED_CONFLICT`）、fingerprint、`locate`（`FOUND`／`NOT_FOUND`／`DUPLICATED`）。驗證：encode 後 decode 得到相同文件；插入列、刪除欄、同格衝突、同一作答格出現在兩格、舊 key 已被取代時的結果都正確。
- [x] 2.7 實作 `google_sheets/testing.py` 的 FakeGoogle（design D16），含其他專案 metadata 不可見、列欄插入刪除時移動或刪除 metadata、錯誤注入。驗證：FakeGoogle 自身的測試涵蓋插入列後 metadata 移動、刪除欄後 metadata 消失、其他專案的 metadata 搜不到也刪不到。

## 3. Google 帳號連結（google-sheets-integration）

- [x] 3.1 建立 `GoogleConnection`、`OAuthState` model 與 migration（design D3、D4）；實作 `GoogleAuthService`：開始連結、回呼、取得 access token（60 秒內到期即延續、`invalid_grant` 刪除連結）、中斷。驗證：單元測試涵蓋延續、延續後沒有新 refresh token、`invalid_grant`、解密失敗視為授權失效、中斷時撤銷失敗仍完成。
- [x] 3.2 實作 `/teacher/google/connect/`、`/teacher/google/callback/`、`/teacher/google/disconnect/` 與 messages 結果訊息；非 localhost 主機時拒絕並說明（design D3）。驗證：測試涵蓋 spec「以老師自己的 Google 帳號授權」「中斷 Google 連結」的所有 scenario（同意、取消、未同意試算表、state 過期／重複使用／其他老師或其他 session、交換失敗），並確認資料庫中沒有明文權杖、轉址網址不含授權碼。
- [x] 3.3 在 `settings.LOGGING` 為 `django.server` 加上 `RedactOAuthParams` 過濾器（design D4）。驗證：測試送出一筆含 `code=…&state=…` 的請求紀錄，輸出中兩者的值被換成 `[已遮蔽]`。

## 4. 讀取學習單與標註草稿（question-import）

- [x] 4.1 實作 `SheetsService.read_sheet`、`replace_annotations`、`locate_answer_cells`、`write_cells`（design D5、D6、D7、D12），含 401 延續後重試一次。驗證：以 FakeGoogle 測試 spec「讀取學習單的分頁與格子」「讀寫 Google 時的錯誤與等待上限」「依標註定位作答格」「寫入指定格子」的所有 scenario，以及「其他系統的標註不受影響」「取代標註失敗時不留下部分結果」。
- [x] 4.2 實作 `questions/annotation.py`（design D8）。驗證：每條規則至少一個拒絕案例（同格兩角色、題目格＝作答格、空白／公式錯誤／過長的題目文字、題號空白／過長／重複、單題形狀、超過 200 題或 10 小題、缺題目格／作答格、題組無小題、無題目）與提醒（作答格已有內容、隱藏列欄、題組只有一小題）；`auto_number` 只重編未手動修改的題號；問題清單最多 50 項並有總數。
- [x] 4.3 建立 `ImportDraft`、`QuestionEvent` model 與 migration（design D11、D15），實作「讀取學習單」服務與 `/teacher/questions/read/`：建立草稿（捨棄舊草稿）、帶回標註並記錄帶回題數與提醒、刪除過期草稿。驗證：測試 spec「讀取學習單並開始標註」「帶回試算表上的標註」的所有 scenario，以及未連結時無法讀取、讀取錯誤時保留連結並顯示錯誤、找不到分頁時列出分頁。
- [x] 4.4 實作 `/teacher/questions/drafts/<uuid>/annotations/`（design D10）：JSON 形狀檢查、正規化、自動編號、revision 條件式更新、延長 30 分鐘、回傳驗證結果。驗證：測試保存成功、revision 衝突回 409 且不覆蓋、過期回 410、超過上限或格式錯誤回 400 且不保存、學生被拒且草稿不變；spec「標註進度的保存與續作」的 scenario。

## 5. 預覽、確認匯入與題目集（question-import、question-set）

- [x] 5.1 建立 `QuestionSet`、`QuestionSetQuestion`、`AnswerSlot` model 與 migration，欄位、限制與 `db_table` 完全照 design D13；建立 `questions/locks.py`（design D14）。驗證：model 測試涵蓋單例限制、`position`／`question_key`／`label` 與題目集唯一、`part_index` 與題目唯一；`makemigrations --check` 無差異。
- [x] 5.2 實作預覽 `/teacher/questions/drafts/<uuid>/preview/`（design D9）：完整驗證不通過時列出問題（最多 50 項＋總數），通過時顯示預覽與「將取代目前的題目集」提示。驗證：測試 spec「預覽匯入」的所有 scenario。
- [x] 5.3 實作確認匯入 `/teacher/questions/drafts/<uuid>/confirm/`（design D11）：鎖定呼叫點、`CONFIRMING` 條件式更新、重新讀取比對、一次 batchUpdate 取代標註、同一交易寫入題目集與事件、清空草稿暫存內容。驗證：測試 spec「確認匯入」的所有 scenario（成功且內容與預覽一致、學習單被修改、只有檢視權限、附加失敗、連按兩次只匯入一次），以及「只保留一份題目集」「題目集保存的內容」「不保存作答格內容」。
- [x] 5.4 實作 `/teacher/questions/reimport/` 與 `/teacher/questions/clear/`（含確認），以及題目操作紀錄。驗證：測試 spec「重新匯入」「清除題目集」「題目操作紀錄」的所有 scenario；清除後試算表上的標註仍在、再次讀取可帶回。
- [x] 5.5 權限：所有 `/teacher/google/...` 與 `/teacher/questions/...` 路由套用 `teacher_required`。驗證：測試以學生身分逐一請求所有新路由（GET 與 POST，含 JSON 端點與回呼）皆被拒並顯示「此功能僅限老師使用」，題目集、草稿、連結資料都不變；未登入者被導向登入頁。

## 6. 題目管理畫面（teacher-navigation、question-annotation）

- [x] 6.1 建立 `templates/questions/manage.html` 與各區塊（design D9）：Google 帳號（未設定／未連結／已連結）、匯入學習單（連結、分頁選單、錯誤）、草稿（標註或預覽）、目前題目集（含重新匯入、清除）；本頁使用較寬的版面。驗證：樣板測試涵蓋 `teacher-navigation`「題目管理畫面」與 `google-sheets-integration`「尚未連結」「Google 串接未設定時的行為」、`question-set`「檢視目前題目集」的 scenario；選單中「題目管理」為目前項目。
- [x] 6.2 實作 `static/js/annotation.js` 與對應 CSS（design D10）：格子呈現與縮放、單題／題組／共同題幹的點選步驟與即時拒絕、題號與順序操作、一次一題與「目前這一題」的狀態轉換、題號總覽、角標與外框、前往其他題、窄螢幕底部面板、自動儲存與衝突／過期提示。驗證：頁面內嵌的 JSON 由測試檢查格式正確且不含權杖；互動行為列入 7.2 人工驗證清單。
- [x] 6.3 檢查 RWD：題目管理頁在 360px、375px、1440px 無水平捲動，按鈕觸控區至少 44×44 px，格子在自己的區塊內捲動。驗證：列入 7.2 人工驗證清單。

## 7. 整合驗證與交付

- [x] 7.1 擴充 `core/tests/test_secrets.py`（design D16）：Google 用戶端密鑰、加密金鑰、FakeGoogle 發出的 access／refresh token 與授權碼，不得出現在連結、回呼、讀取、標註保存、預覽、確認、錯誤等回應內容、轉址網址與紀錄中；資料庫中沒有明文權杖。驗證：測試通過。
- [x] 7.2 README 加入「Google Cloud OAuth 用戶端設定」（建立專案、啟用 Google Sheets API、同意畫面「測試」模式與測試使用者、網頁應用程式用戶端與重新導向 URI `http://localhost:8000/teacher/google/callback/`、把用戶端 ID／密鑰／加密金鑰填入 `.env`、測試模式 7 天失效、請一直使用同一個 Google Cloud 專案、老師須用 localhost 開啟），以及本 change 的人工驗證清單（對應六份 spec 的 scenario，含標註編輯器的逐題切換、總覽、縮放、窄螢幕面板，真實 Google 的插入列欄後帶回、刪除欄後提醒、只有檢視權限、版本記錄確認試算表未變、中斷連結後 Google「第三方存取」已移除）。驗證：依 README 可從全新 `.env` 完成「連結 Google → 讀取單題範例 → 標註 6 題 → 預覽 → 確認匯入 → 插入 2 列後重新匯入」。
- [x] 7.3 執行 `python manage.py test --settings=buzzer.settings_test` 與 `openspec validate sheets-question-import --strict` 並記錄結果；交由使用者依人工驗證清單操作。驗證：自動測試全數通過、驗證通過，使用者回報人工驗證結果。
- [x] 7.4 經使用者確認後 commit、推送 branch，並提供 pull request 的標題與內文（使用者在 GitHub 網頁開 PR），說明對應的 SpecKit 功能（003 與 006 的標註逐題切換）。驗證：GitHub 上可看到該 branch。

## Workflow follow-up

- PR 合併後執行 archive，讓六份 spec 進入 `openspec/specs/`；change 3 依 design D13 讀取題目集，並改寫 `questions/locks.py` 加入活動中鎖定。
