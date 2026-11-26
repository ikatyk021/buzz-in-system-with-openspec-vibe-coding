# Design：Google 試算表串接與學習單題目匯入

## Context

- 動機見 `proposal.md`；行為規格見 `specs/`（新增 `google-sheets-integration`、`question-annotation`、`question-import`、`question-set`，修改 `app-foundation`、`teacher-navigation`）。
- 建立在 change 1（`foundation-auth-groups`，已合併並封存）之上，沿用：`core/errors.py` 的 `UserError`（原因＋修正方式）、`core/permissions.py` 的 `teacher_required`、`core/context_processors.py` 的 `TEACHER_NAV`、`templates/teacher_base.html`、`static/css/tokens.css`／`app.css`、`buzzer/config.py` 的 `load_config()`、`buzzer/settings_test.py`（執行時隨機產生機敏值）、`core/tests/test_secrets.py`。`/teacher/questions/` 目前只有標題與一句說明。
- 對齊來源：SpecKit `main` 分支 `specs/003-sheets-question-import/`（spec、data-model、research R1～R11、contracts）與 `specs/006-teacher-nav-annotation-paging/`（`contracts/ui-routes.md` §4 標註區、`data-model.md` §3「目前這一題」）。SpecKit 的實作（`backend/src/domain/annotationCodec.ts`、`shared/src/annotation.ts`、`backend/src/integrations/google/*`）也拿來對照訊息文字與規則。
- 與使用者確認過的決定（2026-11-25）：
  1. 授權範圍與權杖保存照 SpecKit：scope `openid email https://www.googleapis.com/auth/spreadsheets`，權杖以 AES-256-GCM 加密存在本機資料庫，金鑰來自環境變數；新增套件 `cryptography`。
  2. 選擇試算表與分頁照 SpecKit：貼上連結＋分頁下拉選單。
  3. 重新匯入照 SpecKit：只保留一份題目集、確認後取代、從試算表上的標註帶回；標註格式**與可見範圍**都與 SpecKit 相同（`PROJECT`，兩組系統互不干擾、也不能互相帶回）。活動中的鎖定由 change 3 加入。
  4. 標註畫面：Django 樣板＋一支原生 JavaScript，自動儲存草稿到伺服器。
- 只在本機執行，老師以 `http://localhost:8000` 開啟系統（change 1 D12）。

## Goals / Non-Goals

**Goals：**

- 以 Django 實作 SpecKit 003＋006 標註逐題切換的可觀察行為；訊息文字與 SpecKit 相同。
- 把題目集資料與「找到／找不到／重複」的定位結果定義清楚，讓 change 3（開始活動時複製題目）與 change 4（寫回）直接使用（見 D12、D13）。
- 自動化測試完全不連網、不使用真實憑證。

**Non-Goals：**

- 老師操作的寫回畫面（change 4）、活動進行中鎖定題目集（change 3，本 change 只留呼叫點，見 D14）。
- 拖曳排序：SpecKit 的實作也只有「上移」「下移」。
- 讀取受保護範圍（SpecKit 005 才用到，change 4 需要時再加）。
- 覆寫授權回呼網址的環境變數（SpecKit 的 `GOOGLE_OAUTH_REDIRECT_URI`）：本專案只在本機執行，網址固定。
- JavaScript 的自動化測試：專案沒有 Node 工具鏈與瀏覽器自動化，標註畫面的互動行為列入人工驗證（與 change 1 側邊選單相同做法）。

## Decisions

### D1. 兩個新 app，依賴方向單向

```text
google_sheets/            # 串接層，沒有畫面；不 import questions
  models.py               # GoogleConnection、OAuthState
  crypto.py               # TokenCipher（AES-256-GCM）
  http.py                 # google_request()：urllib、15 秒逾時、GoogleHttpError
  oauth.py                # OAuthClient：授權網址、交換授權碼、延續、撤銷、取得 email
  gateway.py              # SheetsGateway：Sheets API v4 的 6 個呼叫
  grid.py                 # A1 工具、GridSnapshot、合併格正規化
  links.py                # parse_sheet_link()
  codec.py                # AnnotationCodec：encode／decode／locate／fingerprint
  errors.py               # Google 錯誤碼 → UserError（D6 的訊息表）
  services.py             # GoogleAuthService、SheetsService（D3、D5、D12）
  logging.py              # 遮蔽請求紀錄中的 code／state（D4）
  testing.py              # FakeGoogle（測試替身，D16）
questions/
  models.py               # ImportDraft、QuestionSet、QuestionSetQuestion、AnswerSlot、QuestionEvent
  annotation.py           # 標註規則（D8）
  services.py             # 讀取建立草稿、保存標註、預覽、確認匯入、重新匯入、清除、紀錄
  locks.py                # 題目集鎖定的呼叫點（目前不鎖，D14）
  views.py、urls.py
templates/questions/      # manage.html 與各區塊
static/js/annotation.js   # 標註編輯器（D10）
```

- `questions` 依賴 `google_sheets`，反之不行；Google 連結／中斷的事件由 `questions` 的 view 記錄到 `QuestionEvent`。change 4 的寫回依賴 `google_sheets.services.SheetsService` 與 `questions.models`。
- 「題目管理」的 view 從 `core` 移到 `questions`，網址名稱仍為 `teacher_questions`，`TEACHER_NAV` 與選單不變。
- 資料表名稱以 `db_table` 設成與 SpecKit 相同（`google_connections`、`oauth_states`、`import_drafts`、`question_sets`、`question_set_questions`、`answer_slots`、`question_events`），方便對照。

*替代方案*：全部放在 `questions` 一個 app —— 寫回（change 4）只需要串接層，拆開後依賴較清楚。照 SpecKit 用前端框架 —— 已與使用者確認採樣板＋原生 JS。

### D2. 設定（`app-foundation`）

- `buzzer/config.py` 的 `Config` 增加 `google_client_id`、`google_client_secret`、`google_token_encryption_key`（後兩者 `repr=False`）與 `google_configured`。規則照 spec：三者全空＝未設定；只填部分或格式不符時加入 `problems`，訊息只列名稱與規則。
- `settings.py` 設定 `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_TOKEN_ENCRYPTION_KEY`、`GOOGLE_CONFIGURED`。名稱含 `SECRET`、`KEY`，Django 的錯誤報告會自動遮蔽。
- `settings_test.py` 在執行時隨機產生三個 Google 設定（用戶端 ID 為隨機字串加 `.apps.googleusercontent.com`），所以測試預設是「已設定」；測試「未設定」時以 `override_settings` 改掉。另設 `GOOGLE_ALLOW_NETWORK = False`（D16）。
- `.env.example` 只加三個名稱、規則與金鑰產生指令，值留空。

### D3. OAuth 授權碼流程（`google-sheets-integration`）

| 路徑 | 方法 | 說明 |
|---|---|---|
| `/teacher/google/connect/` | POST | 建立 `OAuthState`（10 分鐘），302 到 Google 授權頁 |
| `/teacher/google/callback/` | GET | Google 導回（change 1 D1 固定的網址），處理後 302 回 `/teacher/questions/` |
| `/teacher/google/disconnect/` | POST | 中斷連結 |

- 授權網址參數照 SpecKit R1：`response_type=code`、`access_type=offline`、`prompt=consent`、`include_granted_scopes=true`、PKCE `S256`、`state`。
- `OAuthState`：`state`（32 bytes 隨機值，PK）、`user`、`session_hash`（目前 session key 的 SHA-256，不存明文）、`code_verifier_enc`（以 TokenCipher 加密）、`redirect_uri`、`created_at`、`expires_at`。每次開始連結時順便刪除過期資料；回呼時取出即刪除（只能用一次）。
- 重新導向 URI 由請求的主機組成：`http://<host>/teacher/google/callback/`，主機必須是 `localhost`（任何埠）。老師若用 `127.0.0.1` 開啟，按「連結 Google 帳號」時直接顯示「Google 帳號連結只能從 localhost 開啟」「請改用 http://localhost:8000 開啟題目管理後再連結」。原因：Google 只接受登記過的網址，而登入 cookie 綁在主機名稱上。
- 回呼的處理順序：`state` 不存在／過期／不是這位老師／session 不符 → 「連結請求已失效…」；`error=access_denied` → 「未完成 Google 帳號連結…」；交換授權碼（帶 `code_verifier`）→ 回傳的 scope 不含 spreadsheets → 撤銷這次取得的權杖、不保存，顯示「需要同意存取 Google 試算表…」；取得 email → 寫入 `GoogleConnection`（已存在則取代）→ 記錄 `GOOGLE_CONNECTED` → 顯示「已完成 Google 帳號連結」。其他失敗顯示「暫時無法完成 Google 帳號連結，請稍後再試」。
- 結果訊息用 Django messages（change 1 的 PRG 做法）而不是 SpecKit 的 `?google=` 查詢參數：畫面上看到的文字相同，而且網址不帶結果、重新整理不會重複顯示，也不需要 `history.replaceState`。
- 回呼一樣套用 `teacher_required`：未登入導向登入頁（轉址不帶授權碼），學生看到「此功能僅限老師使用」。

*替代方案*：`google-auth-oauthlib` —— 只為 4 個端點引入多個套件，且 mock 較繁瑣（與 SpecKit R1 的理由相同）。

### D4. 權杖保存、延續與紀錄遮蔽

- `GoogleConnection`（每位老師一筆，`user` 為主鍵）：`google_email`、`refresh_token_enc`、`access_token_enc`（可空）、`access_token_expires_at`（可空）、`scopes`、`connected_at`、`last_used_at`。
- `TokenCipher`：`cryptography` 的 `AESGCM`，金鑰為 `GOOGLE_TOKEN_ENCRYPTION_KEY` 解碼後的 32 bytes；每筆密文帶獨立 12-byte nonce，存成 `v1.<nonce base64>.<密文＋tag base64>`。解密失敗（被竄改或換過金鑰）視為授權失效：刪除連結並請老師重新連結。
- `GoogleAuthService.get_access_token(user, force_refresh=False)`：access token 剩餘不到 60 秒就用 refresh token 延續；Google 回 `invalid_grant` 時刪除連結並丟出「授權已失效」。延續的回應沒有新的 refresh token 時保留舊的。
- 中斷連結：先呼叫 Google 撤銷端點（失敗只記錄狀態碼，不阻擋），再刪除資料列，記錄 `GOOGLE_DISCONNECTED`。
- **紀錄遮蔽**：`runserver` 的請求紀錄（logger `django.server`）會印出完整網址，回呼網址帶有 `code` 與 `state`。在 `settings.LOGGING` 為 `django.server` 加上 `google_sheets.logging.RedactOAuthParams` 過濾器，把查詢字串中的 `code`、`state` 值換成 `[已遮蔽]`。Google 錯誤只記錄狀態碼與錯誤種類，不記錄回應內容與含權杖的請求。

### D5. 呼叫 Google：`urllib`、15 秒、錯誤對應

- `google_sheets/http.py` 的 `google_request(method, url, *, token=None, json=None, form=None)` 以 `urllib.request.urlopen(..., timeout=15)` 呼叫，回傳解析後的 JSON；非 2xx、逾時或網路錯誤丟出 `GoogleHttpError(status, reason)`（逾時、網路錯誤的 status 為 0）。
- `SheetsService` 呼叫前取得 access token；Google 回 401 時強制延續後重試一次，仍失敗才視為授權失效（SpecKit `withToken`）。
- 錯誤對應照 SpecKit R2：401／`invalid_grant` → 授權失效；403 讀取 → 沒有檢視權限、寫入 → 沒有編輯權限；404 → 找不到試算表；429 → 使用量超過上限；400 `FAILED_PRECONDITION` → 不是原生試算表；其他（含 5xx、逾時、網路）→ 暫時無法連線。訊息與修正方式集中在 `google_sheets/errors.py`，文字與 `google-sheets-integration` spec 的表格相同，以 `UserErrorException` 交給 view 顯示。

### D6. 讀取學習單（照 SpecKit R2）

`SheetsService.read_sheet(user, spreadsheet_id, sheet_id | None)` 依序呼叫：

1. `GET spreadsheets/{id}?fields=properties.title,sheets.properties(sheetId,title,index)`：試算表名稱與分頁清單；依 `sheet_id`（或第一個分頁）選分頁，不存在則丟出「找不到指定的分頁」並附分頁清單。
2. `GET spreadsheets/{id}/values/'{分頁}'?fields=values`：以回傳的 `values` 計算實際使用範圍（Google 會去除尾端空白列欄），判斷空白分頁與 500 列／52 欄上限。
3. `POST spreadsheets/{id}/developerMetadata:search`：以三個 `metadataKey`＋`sheetId`（`INTERSECTING_LOCATION`）取回本系統的標註。
4. `GET spreadsheets/{id}?ranges='{分頁}'!A1:{右下角}&includeGridData=true&fields=sheets(merges,data(rowMetadata(hiddenByUser,hiddenByFilter),columnMetadata(hiddenByUser),rowData(values(formattedValue,effectiveValue(errorValue)))))`：範圍為使用範圍＋2 列 2 欄，並涵蓋目前所有標註所在的格子，取得文字（`formattedValue`）、公式錯誤、合併範圍、隱藏列欄；再擴大到涵蓋合併範圍（皆不超過上限）。

與 SpecKit 的差異：SpecKit 先讀格子、最後才讀標註，空白的作答欄若在「使用範圍＋2」之外（例如刪除左邊的欄後往左移、但仍超出範圍），帶回的標註會被默默丟掉。這裡先讀標註再決定範圍，避免這種情況；老師看到的行為不變。

回傳 `SheetData`：來源資訊、分頁清單、`GridSnapshot`（`row_count`、`column_count`、只列非空白格的 `cells`、`merges`、`hidden_rows`、`hidden_columns`）、metadata 清單。分頁名稱在 A1 範圍中以單引號包住（內部的 `'` 改為 `''`）。

### D7. 試算表上的標註：developer metadata（照 SpecKit R3，格式完全相同）

| metadataKey | 附在 | value |
|---|---|---|
| `qimport.set` | 分頁 | `{"v":1,"qs":[{"q":題目key,"n":題號,"m":0或1,"k":"S"或"G","np":小題數,"s":0或1}]}` |
| `qimport.row` | 被標註格子所在的列（每列一筆） | `[{"c":欄錨點,"q":題目key,"p":小題序,"r":"Q"、"A"或"S"}]`（共同題幹 `p` 為 -1） |
| `qimport.col` | 被標註格子所在的欄（每欄一筆） | `{"c":欄錨點}`（6 個小寫英數字，每次確認匯入重新產生） |

- `visibility` 一律 `PROJECT`：只有本系統的 Google Cloud 專案讀得到。搜尋與刪除都只會碰到自己的 metadata，所以同一份學習單上 SpecKit 組系統的標註不受影響（spec「其他系統的標註不受影響」）。
- Developer metadata 只能附在整列、整欄或分頁上，所以用「列錨點 × 欄錨點」表示一格；Google 在插入或刪除列欄時會移動或刪除這些 metadata，標註因此跟著格子走。
- 取代標註：一次 `spreadsheets:batchUpdate`，先 `deleteDeveloperMetadata`（本分頁、三個 key），再逐筆 `createDeveloperMetadata`；batchUpdate 整批成功或整批失敗。
- `AnnotationCodec.decode(entries, snapshot)` 還原標註文件：欄錨點找不到（欄被刪除）或列 metadata 沒有該格（列被刪除）→ `RESTORED_CELL_MISSING`；兩個標註落在同一格 → 兩者都設為未指定並 `RESTORED_CONFLICT`；超出目前顯示範圍的格子設為未指定。`encode` 後 `decode` 必須得到相同的文件（往返測試）。
- `fingerprint(entries)`：本系統 metadata 排序後的 SHA-256，用於 D11 的修改偵測。

### D8. 標註規則（`questions/annotation.py`）

- 照 SpecKit `shared/src/annotation.ts` 移植成 Python：上限（500 列、52 欄、200 題、10 小題、2,000 字、題號 20 字、問題清單 50 項）、`normalize`（合併格正規化為左上角）、`auto_number`（未手動修改的題號依順序重編）、`validate(doc, snapshot, complete)` 回傳 `issues`、`warnings`、`total_issues`。問題代碼（`CELL_ROLE_CONFLICT`、`MISSING_ANSWER_CELL`…）與訊息文字都與 SpecKit 相同。
- 標註文件（`AnnotationDocument`）的 JSON 形狀與 SpecKit 相同：`{"questions":[{"key","label","labelManual","kind","stemCell","parts":[{"questionCell","answerCell"}]}]}`，題目 key 為 4～12 個小寫英數字，由編輯器產生並在草稿內唯一。
- **規則只有伺服器這一份實作**：編輯器每次自動儲存後，伺服器回傳正規化後的標註與驗證結果，畫面上的錯誤清單與題號總覽的「⚠」都以這份結果為準。點格子當下的即時拒絕（格子已有其他角色、題目格沒有文字或為公式錯誤值）只用到格子內容與目前標註，由編輯器直接判斷，訊息文字相同。

*替代方案*：JavaScript 也實作一份完整驗證 —— 兩份規則容易不一致，而本機往返只需數十毫秒。

### D9. 題目管理頁與路由

| 路徑 | 方法 | 回應 |
|---|---|---|
| `/teacher/questions/` | GET | 題目管理頁 |
| `/teacher/questions/read/` | POST | 讀取學習單（`link`、選填 `sheet_id`）；成功 302 回題目管理，失敗重新顯示頁面、保留連結並顯示錯誤（找不到分頁時列出分頁） |
| `/teacher/questions/drafts/<uuid>/annotations/` | POST（JSON） | 自動儲存（D10） |
| `/teacher/questions/drafts/<uuid>/preview/` | GET | 通過時顯示預覽；不通過時顯示標註畫面並列出問題（422） |
| `/teacher/questions/drafts/<uuid>/confirm/` | POST | 確認匯入（D11），302 回題目管理並顯示「已匯入 N 題」 |
| `/teacher/questions/reimport/` | POST | 重新匯入（以題目集的試算表 ID 與分頁 ID 建立草稿） |
| `/teacher/questions/clear/` | POST | 清除題目集（`data-confirm` 確認，沿用 change 1 的 `confirm.js`） |

- 全部套用 `teacher_required`，會改變資料的都用 POST 並有 CSRF 保護（JSON 端點以 `X-CSRFToken` 標頭送出）。
- 頁面由上而下：「Google 帳號」→「匯入學習單」→ 進行中的草稿（標註或預覽）→「目前題目集」（`teacher-navigation` spec）。預覽頁與目前題目集完全由伺服器產生；標註區由 D10 的 JavaScript 依頁面內嵌的 JSON（`json_script`）畫出。
- 題目管理頁需要較寬的版面（格子＋標註區），只在本頁讓 `site-main` 改用較寬的上限（例如 1280px）；640px 以上格子在左、標註區在右，未滿 640px 上下排列，標註區為底部可收合面板。

### D10. 標註編輯器：`static/js/annotation.js`

- 原生 JavaScript、不引入套件，載入頁面內嵌的草稿（格子快照、標註文件、revision、驗證結果）後畫出格子與標註區。
- 格子：CSS Grid，合併格以 `grid-row`／`grid-column` 跨格，隱藏列欄淡色，欄列標題固定在捲動區塊的上方與左方；縮放 50／75／100／150／200%（基準每格 96×44 px）；點選以事件委派處理。角標為「題1」「答1」「題1-2」「幹3」，目前這一題的角標加外框並 `data-current="true"`。
- 標註區照 SpecKit 006 `contracts/ui-routes.md` §4：標題列「標註題目（N 題）」＋「新增題目」「清除所有標註重新開始」；題號總覽（`aria-current`、有錯加「⚠」與 `aria-label`「第 N 題，有錯誤」）；「上一題」「第 X 題／共 N 題」（`aria-live="polite"`）「下一題」；步驟提示與「取消」；選取格資訊與「前往第 N 題」；目前這一題的編輯卡片（題號、改為單題／題組、上移、下移、刪除、共同題幹、各小題的指定題目格／指定作答格／刪除小題、新增小題、這一題的錯誤與提醒）。
- 「目前這一題」的狀態轉換完全照 SpecKit 006 `data-model.md` §3（`goTo`／`goPrev`／`goNext` 會先取消步驟；刪除後取原本的下一題、否則上一題；移動後 key 不變；清除後為空；載入時為第 1 題）。
- 窄螢幕：開始點選格子的步驟時自動收合底部面板、步驟完成後展開，收合列也提供「預覽匯入」（SpecKit 人工驗證時發現的遮擋問題）。
- 自動儲存：變更後 400 ms 防抖，`POST` `{revision, annotations}`；顯示「儲存中…」「已自動儲存」「儲存失敗」＋「重試」。伺服器回 409 時顯示「此學習單已在其他視窗修改」＋「重新載入」；410 時顯示草稿失效訊息；被導向登入頁時提示重新登入。按「預覽匯入」前先送出尚未儲存的變更。
- 伺服器端保存（`questions.services.save_annotations`）：檢查 JSON 形狀（型別、A1 格式、key 格式與唯一、題數 ≤ 200、小題 ≤ 10，不合格回 400 且不保存）→ 正規化合併格 → 自動編號 → 以 `revision` 做條件式更新（不符回 409）→ 延長 30 分鐘 → 回傳正規化後的文件與完整的驗證結果（含缺題目格、缺作答格等完整性問題）。與 SpecKit 的差異：SpecKit 編輯時只回報結構性問題，所以缺作答格的題目在總覽上不會出現「⚠」，與他們 006 spec US4 的獨立測試（缺作答格的題目要標示有錯）不一致；這裡依 `question-annotation` spec「題號總覽」，凡是會阻擋預覽的問題都標示「⚠」。

### D11. 標註草稿與確認匯入（`question-import`）

- `ImportDraft`（`import_drafts`）欄位照 SpecKit data-model §1.3：`id`（UUID）、`user`、`status`、`spreadsheet_id`、`spreadsheet_title`、`sheet_id`、`sheet_title`、`source_url`、`sheets_json`、`snapshot_json`、`metadata_fingerprint`、`annotations_json`、`restored_count`、`revision`、`created_at`、`updated_at`、`expires_at`；另加 `restore_warnings_json`（重新整理後仍能顯示帶回時的提醒）與 `origin`（`IMPORT`／`REIMPORT`，決定紀錄的事件類型）。條件式唯一限制：每位老師最多一筆 `OPEN`。
- 建立新草稿時，該老師既有的未完成草稿直接刪除；讀取題目管理頁時順便刪除所有已過期的草稿。確認匯入成功後，草稿改為 `CONFIRMED`，並清空 `snapshot_json`、`annotations_json`、`sheets_json`（`question-set` spec「不保存作答格內容」；保留資料列只為了重複確認時回傳同一結果）。
- 狀態：`OPEN` →（條件式更新搶到確認權）`CONFIRMING` → 成功 `CONFIRMED`／失敗退回 `OPEN`。重複送出時條件式更新 0 筆：已 `CONFIRMED` 就直接顯示「已匯入 N 題」，`CONFIRMING` 中則顯示「匯入進行中，請稍候」。
- 確認匯入的順序：檢查鎖定（D14）→ 完整驗證 → 重新讀取（D6）並比對：使用範圍的列數欄數、合併範圍、每個被標註格子的文字、本系統 metadata 的 fingerprint，任一不同 → 「學習單在標註期間被修改」→ `codec.encode` 後以一次 batchUpdate 取代標註（403 → 沒有編輯權限）→ 同一個資料庫交易內：刪除舊題目集、寫入新題目集與題目、草稿改為 `CONFIRMED`、記錄 `IMPORTED` 或 `REIMPORTED`。題目文字取自草稿的快照（即老師在預覽看到的內容），所以保存結果與預覽一致。

### D12. 依標註定位作答格與寫入格子（給 change 4）

```python
# google_sheets/codec.py
FOUND = "FOUND"            # 找到：恰好一格，且該格沒有其他標註
NOT_FOUND = "NOT_FOUND"    # 找不到：沒有這個作答格的標註（列或欄已刪除、標註被移除或已被新的匯入取代）
DUPLICATED = "DUPLICATED"  # 重複：同一作答格的標註在兩格以上，或該格同時有其他標註

@dataclass(frozen=True)
class SlotLocation:
    question_key: str
    part_index: int
    status: str            # FOUND | NOT_FOUND | DUPLICATED
    cell: str | None       # A1（例如 "G7"），只有 FOUND 時有值
```

- `SheetsService.locate_answer_cells(user, spreadsheet_id, sheet_id, slots)`：`slots` 是 `(question_key, part_index)` 的清單（change 4 從活動的題目快照取得），依序回傳每一個的 `SlotLocation`。只用 `qimport.row` × `qimport.col` 判斷，不依賴 `qimport.set`，所以題目集被重新匯入、換了題目 key 之後，舊 key 會得到 `NOT_FOUND`。
- `SheetsService.write_cells(user, spreadsheet_id, sheet_id, updates)`：`updates` 為 `(A1, 文字)` 清單；先以分頁 ID 找到目前的分頁名稱（改名後仍可寫入），A1 格式不正確則整批拒絕，以一次 `values:batchUpdate`（`valueInputOption=RAW`）寫入。
- 兩者在本 change 只有自動化測試，沒有畫面。

### D13. 與 `buzzer-activity-core`（change 3）的資料約定

本 change 擁有下列 model（app `questions`），change 3 只讀取、不修改。命名對齊 SpecKit 003 `data-model.md`。

**`QuestionSet`**（`question_sets`；單例，最多一筆，主鍵固定為 1，以 `QuestionSet.objects.first()` 取得目前題目集）

| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | 整數 PK | 固定為 1（CHECK） |
| `spreadsheet_id` | 字串（≤100） | 來源試算表 ID |
| `spreadsheet_title` | 文字 | 匯入當下的試算表名稱 |
| `sheet_id` | 整數（≥0） | Google 分頁 ID（＝連結中的 `gid`；分頁改名後仍不變） |
| `sheet_title` | 文字 | 匯入當下的分頁名稱 |
| `source_url` | 文字（≤2,000） | 老師貼上的連結（或重新匯入時沿用的連結） |
| `question_count` | 整數 1–200 | 題數 |
| `slot_count` | 整數 1–2,000 | 作答格數 |
| `imported_at` | 時間 | 匯入時間 |
| `imported_by` | FK → `accounts.User`（PROTECT） | 匯入者 |
| `draft_id` | UUID（唯一） | 來源草稿，用於重複確認 |

**`QuestionSetQuestion`**（`question_set_questions`；`question_set.questions.order_by("position")`）

| 欄位 | 型別 | 說明 |
|---|---|---|
| `question_set` | FK（CASCADE，`related_name="questions"`） | |
| `position` | 整數（1 起算） | 題目順序＝搶答題目清單順序；與題目集唯一 |
| `question_key` | 字串（4–12 小寫英數） | 試算表標註中的題目識別；與題目集唯一 |
| `label` | 字串（1–20） | 題號；與題目集唯一 |
| `kind` | `SINGLE`／`GROUP` | 單題／題組 |
| `stem_text` | 文字，可空 | 題組的共同題幹文字 |
| `stem_cell` | 字串，可空 | 共同題幹位置（A1） |

**`AnswerSlot`**（`answer_slots`；`question.slots.order_by("part_index")`）

| 欄位 | 型別 | 說明 |
|---|---|---|
| `question` | FK（CASCADE，`related_name="slots"`） | |
| `part_index` | 整數（0 起算） | 單題為 0；與題目唯一 |
| `part_label` | 字串，可空 | 題組為「（1）」「（2）」…；單題為空 |
| `question_text` | 文字（1–2,000） | 匯入當下的題目文字 |
| `question_cell` | 字串 | 題目格位置（A1） |
| `answer_cell` | 字串 | 作答格在匯入當下的位置（A1）；寫回時找不到標註才參考 |
| `answer_had_content` | 布林 | 匯入時作答格是否已有內容（不保存內容本身） |

- 作答格的識別＝`QuestionSetQuestion.question_key`＋`AnswerSlot.part_index`，與 D12 的 `SlotLocation` 相同。
- 開始活動時（change 3），在同一個交易內複製：題目集的 `spreadsheet_id`、`spreadsheet_title`、`sheet_id`、`sheet_title`、`source_url`；每題的 `question_key`、`position`、`label`、`kind`、`stem_text`；每個作答格的 `part_index`、`part_label`、`question_text`、`answer_cell`。之後重新匯入或清除題目集都不影響該場活動。
- 位置一律是合併範圍的左上角、A1 表示法、不含分頁名稱；畫面上呈現為「分頁名稱!A1」。
- 這份約定也寫在共用筆記資料夾的 `sheets-question-import-data-contract.md`（給平行規劃的 change 3），以本節為準。

### D14. 活動中鎖定題目集的呼叫點

SpecKit 004 FR-005 規定活動未結束時不可重新匯入或清除題目集，屬於 change 3。本 change 在 `questions/locks.py` 提供 `question_set_lock_error() -> UserError | None`（目前一律回 `None`），並在「確認匯入」「重新匯入」「清除題目集」的服務函式開頭呼叫；有錯誤時拒絕且資料不變。change 3 只要改寫這個函式，不必改動匯入流程。

### D15. 題目操作紀錄

`QuestionEvent`（`question_events`）：`at`、`actor`、`type`（`GOOGLE_CONNECTED`、`GOOGLE_DISCONNECTED`、`IMPORTED`、`REIMPORTED`、`CLEARED`）、`spreadsheet_id`、`sheet_title`、`question_count`（後三者可空）。不存權杖、email 以外的個資或學習單內容。沒有畫面，以測試與資料庫檢查驗證。

### D16. 測試策略（不連網、不用真實憑證）

- **安全閥**：`settings_test` 設 `GOOGLE_ALLOW_NETWORK = False`；`google_sheets/http.py` 在這個設定下若真的要開網路連線就丟出例外，任何漏掉 mock 的測試都會失敗。
- **FakeGoogle**（`google_sheets/testing.py`）：記憶體中的假 Google，同時提供 OAuth 與 Sheets 的介面；可放入多份虛構試算表（兩份範例的版面與變化版面，內容為虛構文字），支援 developer metadata 的建立、刪除、搜尋（含「其他專案的 metadata 看不到」），以及 `insert_rows`、`delete_rows`、`insert_columns`、`delete_columns`，依 Google 的規則移動或刪除 metadata；可注入 401、403、404、429、400 `FAILED_PRECONDITION`、逾時與 `invalid_grant`。測試以 context manager 替換 `google_sheets.services` 取得 gateway 與 OAuth client 的函式。
- **HTTP 轉接器測試**：替換 `urlopen`，回放虛構的 JSON 回應，檢查請求網址、`fields`、標頭、`timeout=15` 與錯誤對應。
- **單元測試**：連結解析、標註規則（每條規則至少一個拒絕案例）、`auto_number`、codec 往返／插入列後 decode／欄被刪除／同格衝突／定位三種狀態、TokenCipher 加解密與竄改、設定的成組規則。
- **整合測試（Django test client）**：OAuth start／callback 各種結果、讀取錯誤、標註保存（revision 衝突、過期、格式錯誤）、預覽阻擋、確認匯入（成功、學習單被修改、無編輯權限、附加失敗、重複確認）、重新匯入帶回、清除、中斷連結、學生被拒且資料不變、spec 中的每個 scenario 至少一個測試。
- **機敏資料掃描**：擴充 `core/tests/test_secrets.py`：Google 用戶端密鑰、加密金鑰、FakeGoogle 發出的 access／refresh token 與授權碼，不得出現在回應內容、轉址網址與紀錄中（含 `django.server` 請求紀錄遮蔽），資料庫中也找不到明文權杖。
- **人工驗證**：標註編輯器的互動（逐題切換、總覽、縮放、窄螢幕面板）、真實 Google 的 OAuth 與 developer metadata 行為、試算表內容與格式未變（版本記錄），寫成 README 清單。

## Risks / Trade-offs

- [Developer metadata 在插入／刪除列欄時的實際行為只能以真實 Google 驗證] → FakeGoogle 依 Google 文件規則模擬；README 人工驗證清單包含「插入 2 列後重新匯入」「刪除作答欄後重新匯入」。
- [確認匯入時「重新比對」與「寫入標註」之間（通常不到 1 秒）若有人插入列，標註可能附到錯的列] → 與 SpecKit 相同接受此風險；重新匯入時可看出並修正，README 註明。
- [標註可見範圍為 `PROJECT`，換用另一個 Google Cloud 專案後舊標註帶不回來] → README 提醒一直使用同一個 Google Cloud 專案與 OAuth 用戶端。
- [Google「測試」模式的授權每 7 天失效] → 系統會顯示「Google 帳號授權已失效」，重新連結即可；README 說明。
- [`urllib` 的逾時是每次網路動作（連線、讀取）各 15 秒，不是整個請求的總時間] → Sheets API 的回應很小，實際上等同 15 秒上限；不為此引入執行緒或新套件。
- [標註編輯器的互動沒有自動化測試] → 規則與資料都在伺服器端驗證並有測試；互動行為逐條列入人工驗證清單。
- [格子最多 500×52 個元素，舊手機可能較慢] → 範例學習單約 15×8；上限與 SpecKit 相同。
- [換掉 `GOOGLE_TOKEN_ENCRYPTION_KEY` 後已保存的權杖無法解密] → 視為授權失效並請老師重新連結，不會顯示錯誤細節。
- [新增 `cryptography` 套件] → 版本鎖定在 `requirements.txt`；它是 Python 生態系最常用的加密套件。

## Migration Plan

- 安裝新套件（`pip install -r requirements.txt`）→ `python manage.py migrate`（新增兩個 app 的資料表，既有資料不變）→ 需要 Google 串接時在 `.env` 填入三個 Google 設定。未填時系統照常運作，只有題目匯入顯示「尚未設定」。
- 回復：移除兩個 app 與其資料表即可，不影響 change 1 的資料。

## Open Questions

（無。）
