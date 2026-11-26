# Tasks：搶答活動核心

> 規格見 `specs/`，做法見 `design.md`（以 D1～D14 標示）。每個任務的驗證方式寫在該任務中。
> **實作前提**：`sheets-question-import` 已合併進 `main`，且使用者已明確指示開始實作。

## 1. 實作前的對齊

- [x] 1.1 把 `main`（已含 `sheets-question-import`）合併到本 branch，執行 `python manage.py test`。驗證：`git log` 可看到 change 2 的合併 commit，既有測試全數通過。
  - 結果：合併 `ad374f9`（Merge pull request #2），無衝突；共用的 `.venv` 依 `requirements.txt` 補裝 change 2 新增的 `cryptography` 後，233 個既有測試全數通過。
- [x] 1.2 **對齊 `sheets-question-import` 的命名**：文件已依 change 2 design D13、D14 對齊（`questions.QuestionSet`／`QuestionSetQuestion`／`AnswerSlot`、`questions/locks.py` 的 `question_set_lock_error()`）。合併後以實際程式比對 design D2 的對照表與 D11 的呼叫點（含是否已在取代／清除題目集的資料庫交易內呼叫）；有差異時更新 design 與 spec。驗證：D2、D11 與 change 2 的程式一致，`openspec validate buzzer-activity-core --strict` 通過。
  - 結果：模型、related name 與欄位名稱和 D2 對照表一致。`question_set_lock_error()` 經 `questions.services.ensure_unlocked()` 在 `reimport`、`confirm`、`clear_question_set` 開頭呼叫，交易內沒有第二次檢查，由 4.7 補上；D11 已寫明位置。spec 不需修改。
- [x] 1.3 比對 SpecKit `main` 最新的 `specs/002-student-buzzer/`、`specs/004-activity-control-monitor/`、`specs/007-answer-countdown-color/` 與本 change 依據的 commit `a47c8dd` 是否有差異；有差異時先與使用者討論再修改文件。驗證：在本任務下記錄比對結果（無差異，或已討論並更新的項目）。
  - 結果（2026-11-26）：GitHub compare `a47c8dd...main` 為 identical，整個 repo 沒有新 commit，無差異。

## 2. 基礎設定（live-sync、user-auth）

- [x] 2.1 建立 Django app `activities`（design D1）並加入 `INSTALLED_APPS`；建立 `activities/clock.py` 的 `now()`。驗證：`python manage.py check` 無錯誤。
- [x] 2.2 SQLite 加上 `init_command = "PRAGMA journal_mode=WAL;"`，`.gitignore` 加入 `*.sqlite3-wal`、`*.sqlite3-shm`（design D13）；README 的「要重來」步驟改為刪除 SQLite 檔與 `-wal`、`-shm`。驗證：`migrate` 後以 `python manage.py dbshell` 執行 `PRAGMA journal_mode;` 得到 `wal`；`git status` 不會列出 `-wal`、`-shm` 檔。
  - 結果：`PRAGMA journal_mode` 回傳 `wal`；`.gitignore` 既有的 `*.sqlite3-*` 已涵蓋 `-wal`、`-shm`（`git check-ignore` 確認），不需新增規則。
- [x] 2.3 `buzzer/settings_test.py` 改以系統暫存資料夾中的檔案作為測試資料庫（design D14），不在 repo 內產生檔案。驗證：`python manage.py test` 全數通過，執行後 repo 內沒有新增的資料庫檔。
  - 結果：測試資料庫為暫存資料夾中的 `buzzer-test-<行程編號>.sqlite3`，執行後自動刪除，repo 與暫存資料夾都沒有殘留。
- [x] 2.4 新增 `core.middleware.SessionMiddleware`（輪詢請求不儲存 session、不重設 cookie）並取代設定中的原生 middleware；新增 `poll_endpoint(role)` 裝飾器：未登入或 session 過期回 JSON 401（含登入頁網址）、角色不符回 JSON 403（「此功能僅限老師使用」／「此頁僅限學生使用」）、加上 no-store（design D10）。驗證：測試「輪詢不改變 session 的到期時間、一般頁面會延長」「session 過期後輪詢回 401 與登入網址」「角色不符回 403 與對應訊息」，涵蓋 `user-auth` 的「開著搶答頁但沒有操作」scenario；既有的閒置逾時測試仍通過。

## 3. 資料模型（activity-control）

- [x] 3.1 依 design D2 建立 `Activity`、`ActivityQuestion`、`ActivityQuestionPart`、`QuestionRound`、`RoundParticipant`、`Submission`、`SubmissionPart`、`ActivityEvent` 與 migration，含所有唯一限制（`is_open`、`(round, group_number)`、`(round, rank)`、每題至多一個已結束且未作廢的輪次）。驗證：模型測試逐一觸發每個唯一限制並得到 `IntegrityError`；`migrate` 成功且不修改既有資料表。

## 4. 活動控制服務（activity-control、group-management）

- [x] 4.1 實作 `start_activity`（design D3）：在單一 IMMEDIATE 交易內檢查條件、複製題目、小題、寫回目標與作答格位置，寫入 `STARTED` 事件。驗證：測試涵蓋「開始活動」「尚未匯入題目」「沒有組別有成員」「結束後重新匯入不影響原活動」「複製失敗時不建立活動」（在複製途中注入例外）「兩個分頁同時開始活動」（第二次被拒且只有一場）。
- [x] 4.2 實作 `close_if_due` 與 `open_question`（design D4、D5）：秒數驗證、建立輪次與參與組別、`QUESTION_OPENED` 事件；到期結算以 `TIME_UP` 結束且 `closed_at = ends_at`。驗證：以可控制時間的測試涵蓋「開放第 1 題」「預覽題組」（服務層回傳完整題組）「秒數不合法」「秒數邊界」「空組不列入」「倒數歸零」「到時沒有任何人在線」「作答中開放另一題」「開放已結束的題目」「連點開始搶答」。
- [x] 4.3 實作 `close_question`、`back_to_waiting`、`end_activity`（design D4）與對應事件。驗證：測試涵蓋「確認結束」「手動結束與時間到同時發生」「回到等待畫面」「還有未開放的題目」「作答中結束活動」（原因為結束活動且保留送出）「活動結束後再操作」「兩個裝置同時結束搶答」，以及 D4 表格中每一格的「已達目標視為成功」與拒絕訊息。
  - 補充：並行測試發現「結束活動」先於另一個裝置的「結束搶答」處理時，後者會回報「活動已結束」；已改為該題已結束即視為成功（「每題只結束一次」：老師不應看到錯誤），design D4 同步更新。
- [x] 4.4 實作預選下一題與「全部完成」判斷（design D4）。驗證：測試「直接開放下一題」的預選結果、從頭找的情況、「全部完成」時沒有預選。
- [x] 4.5 實作題目結果與有效輪次的讀取函式（design D2）：只讀未作廢的輪次。驗證：測試「有組別送出」「無人送出」的結果欄位；把某輪次手動標為作廢後，該輪不出現在結果中（「只讀取有效輪次」）；測試「一題的事件」事件順序、操作者與不含答案內容。
- [x] 4.6 實作 `assert_group_change_allowed`（先到期結算，design D11），並在 `teams.services` 的 `set_group_count`、`assign_group`、`self_select_group` 交易內呼叫。驗證：測試涵蓋 `group-management` 的「作答中指派組別」「作答中學生自選組別」「題目結束後可調整」，以及作答中設定組數被拒；既有組別測試全數通過。
- [x] 4.7 改寫 `questions/locks.py` 的 `question_set_lock_error()`：有未結束的活動時回傳「搶答活動進行中，無法變更題目集」「請先結束活動」；若 change 2 只在服務開頭呼叫，另在取代與清除題目集的資料庫交易內補呼叫一次（design D11）。驗證：測試涵蓋「活動中清除題目集」（清除、確認匯入、重新匯入皆被拒且題目集不變）「活動結束後可變更」，以及活動中仍可讀取學習單與編輯標註草稿；change 2 的既有測試全數通過。

## 5. 學生送出服務（student-buzzer）

- [x] 5.1 實作 `submit`（design D6）：依判定順序回傳訊息、在 IMMEDIATE 交易內決定順位、寫入送出與各小題答案。驗證：測試涵蓋「送出成功」「空白答案」「字數邊界」（500／501）「題組有小題空白」「題組送出成功」「結束瞬間才送出」「活動已結束」「未分組學生開啟作答中的題目」「兩個分頁同時送出」（第二筆被拒），以及沒有活動、題目不是目前題目、結束時間點當下送出被拒；答案以去除前後空白的內容保存、換行與特殊字元原樣保留。
- [x] 5.2 新增並行測試（`TransactionTestCase`，10 個執行緒同時送出，design D14）。驗證：「十組同時送出」順位 1–10 不重複、只有一筆順位 1、`received_at` 依順位遞增；連續執行 5 次皆通過。
  - 結果：測試本身連續執行 5 輪；整個測試套件另外連續執行 3 次皆通過。

## 6. 畫面資料與資訊隔離（student-buzzer、activity-monitor）

- [x] 6.1 實作 `StudentView`、`TeacherView` 與版本雜湊（design D7、D9）：組名「第 n 組」、送出時間「開放後 x.x 秒」（四捨五入到 0.1）、目前活動的判定（無活動／進行中／最近一場已結束）。驗證：測試「作答中取得狀態」（作答中的學生資料不含他組任何資料）、「學生取得活動資料」、版本在狀態不變時相同、有新送出或換階段時不同、送出時間的四捨五入。

## 7. 老師搶答活動頁（activity-control、activity-monitor、teacher-navigation）

- [x] 7.1 把 `/teacher/` 的 view 移到 `activities`（URL 名稱 `teacher_activity` 不變），建立頁面骨架：狀態列（階段、「已完成 N／M 題」、連線狀態、「結束活動」）、主要區、題目清單，1024px 以上兩欄；開始面板含題目集來源與題數、參與組別與人數、「前往題目管理」「前往組別管理」連結（design D8）。驗證：測試「條件齊全」「缺少條件」「開始活動面板的連結」（兩個連結分別指向題目管理與 `/teacher/students/`）；`core/tests/test_pages.py` 中原本檢查佔位文字的測試改為檢查新內容，側邊選單相關測試全數通過。
- [x] 7.2 樣板：開放表單（完整題目、秒數預設 60、`?q=` 指定題目、「開始搶答」）、監控看板（剩餘時間、「已送出 N／M 組」、各組列、「目前最快」、不要投影的提醒、全部送出提示、「結束搶答」）、結果看板（「第 N 題結果」、結束原因、「搶答成功」、「未送出」、「本題無組別送出答案」）、題目清單狀態、活動摘要與「開始新活動」；答案經跳脫並保留換行，超過 6 行可展開／收合。驗證：樣板測試逐一涵蓋 `activity-monitor` 的「剛開放」「組別陸續送出」「題組答案」「作答中的提醒」「全部送出但時間未到」「三組送出後結束」「無人送出」「進行中的清單」「答案含 HTML」，以及 `activity-control` 的「全部完成」「檢視摘要」「開始新活動」。
- [x] 7.3 老師操作端點（開始、開放、結束搶答、回到等待、結束活動，回傳 JSON）與已結束題目的結果片段端點（design D8、D9）；確認文字由伺服器放在 `data-confirm`。驗證：測試「學生直接送出老師操作」（每個端點都回 403、狀態不變）、未登入導向或回 401、結果端點對未結束的題目回 404 且不改變任何狀態（「作答中查看前一題」的伺服器部分）、結束活動的確認文字依作答中與未開放題數組成。
- [x] 7.4 `static/js/teacher-activity.js`：以 fetch 送出操作（「處理中…」、停用按鈕、錯誤以「原因＋修正方式」顯示並保留輸入）、`window.confirm` 確認視窗、`<dialog>` 結果對話框（design D9）；README 人工驗證清單加入本節的互動項目（確認後結束／取消、連點、兩個裝置同時操作、作答中查看前一題、對話框關閉後回到看板）。驗證：依 README 清單在瀏覽器逐項操作通過。
  - 結果（實作者在內建瀏覽器操作）：秒數錯誤顯示並保留輸入；確認視窗取消時仍在作答、確定後顯示「結束原因：手動結束」；作答中「查看結果」對話框顯示前一題結果，關閉後回到原本的看板。完整清單待使用者依 README 操作（10.3）。

## 8. 學生搶答頁（student-buzzer、group-management）

- [x] 8.1 學生首頁已分組時加上「進入搶答」按鈕連到 `/student/buzzer/`。驗證：測試「已分組可進入搶答」「尚未分組」（無按鈕）、「老師尚未開放分組」仍通過。
- [x] 8.2 建立 `/student/buzzer/`（全站頁首＋「課堂搶答」、組別標籤、「回學生首頁」）與各階段片段：沒有活動、等待開放、作答中（題號、題目、倒數、單題或題組作答區、「送出後不可修改」、字數）、本組已送出、結果揭曉（順位、組名、各小題答案、本組結果、無人送出）、活動結束、未分組提示（design D8）。驗證：測試「學生開啟搶答頁」「老師開啟搶答頁」「沒有進行中的活動」「等待開放」「題目開放」「活動結束」「揭曉順位」「本組未送出」「無人送出」「連續兩題」，以及結果揭曉不含送出時間與送出者。
- [x] 8.3 送出端點（JSON，design D6、D9）與 `static/js/student-buzzer.js`：即時字數（以 code point 計）、「送出中…」並停用、錯誤顯示在作答區並保留內容、成功後立即輪詢；README 人工驗證清單加入本節的互動項目（一鍵送出無確認視窗、同組兩個分頁同步、字數計數、題組小題錯誤）。驗證：端點測試回傳的 JSON 不含順位；依 README 清單在瀏覽器逐項操作通過。
  - 結果（實作者在內建瀏覽器操作）：字數即時更新；題組只填（1）送出顯示「第（2）小題答案不可為空」並把游標移到（2）、內容保留；送出後兩端 1 秒內更新。完整清單待使用者依 README 操作（10.3）。

## 9. 即時同步與作答倒數（live-sync、answer-countdown）

- [x] 9.1 老師與學生的輪詢端點（`version`、`server_now`、`html`，design D9），套用 `poll_endpoint` 並先到期結算。驗證：測試兩個端點的 JSON 欄位、狀態不變時 `version` 相同、時間到後第一次輪詢即回傳已結束、「已送出後重新整理」「老師換裝置」的伺服器端內容正確。
- [x] 9.2 `static/js/live-sync.js`：每 0.5 秒輪詢（不重疊、2 秒逾時）、版本改變才替換區塊、連續 2 次失敗顯示斷線提示並停用操作、恢復後移除、`visibilitychange` 立即輪詢、401 導向登入頁（design D9、D10）；README 人工驗證清單加入「老師開放題目」（10 個學生分頁＋老師 2 個裝置 1 秒內同步）、「斷線時嘗試送出」、「斷線期間題目結束」（以瀏覽器開發者工具切換離線）、「作答中持續輸入」、閒置逾時後自動回到登入頁（暫時把 `SESSION_IDLE_MINUTES` 設為 5 驗證）。驗證：依 README 清單在瀏覽器逐項操作通過。
  - 結果（實作者在內建瀏覽器操作）：開始活動與開放題目後學生頁自動更新；輸入期間輪詢不影響內容與游標；停止伺服器模擬斷線時兩端出現提示列、按鈕停用、老師狀態列顯示「連線中斷」，重新啟動後自動恢復。完整清單待使用者依 README 操作（10.3）。
- [x] 9.3 倒數（design D12）：Python 端倒數規則與 `_countdown.html`（首次產生頁面即含正確文字與 `data-phase`）、`live-sync.js` 的同一套規則（`URGENT_SEC = 10`、無條件進位、每 250 ms 更新、伺服器時間差）、CSS 顏色只用 `--color-primary`／`--color-accent`、學生作答頁 `.answering-head` 固定列與斷線提示列下方的位置、作答框 `scroll-margin-top`。驗證：單元測試逐列涵蓋 SpecKit 007 `contracts/ui-countdown.md` 的表格（11000／10400／10000／1／0）與「超過一分鐘」「剩 3 秒時重新整理」「設定 5 秒」的伺服器端初始呈現；README 人工驗證清單加入「中途重新整理」「裝置時鐘不準」「由深藍變橘色」（與老師看板並排比對）「歸零後等待結果」「已送出仍看到倒數」「題組內容很長」（375px）「斷線時捲動」。
  - 結果（實作者在內建瀏覽器操作）：15 秒題目的學生頁與老師看板倒數一致，`00:10` 時同時變為 `rgb(255, 107, 74)`；375px 捲動時倒數列固定在頂端、斷線時固定在提示列下方（top 40px）。
- [x] 9.4 `app.css` 補上活動頁與搶答頁樣式（看板、組別列、狀態徽章、結果列表、斷線提示列、`white-space: pre-wrap`），沿用既有按鈕：主要（開始活動、開始搶答、送出答案、進入搶答）、破壞性（結束搶答、結束活動）。驗證：既有的「可點擊元件至少 44px」「無水平捲動規則」測試仍通過；README 人工驗證清單加入 375px／1440px 下老師頁與搶答頁無水平捲動、50 組與 10 個小題可捲動瀏覽（「手機寬度與 50 組」）。
  - 結果（實作者在內建瀏覽器操作）：1024px 時清單在左、主要區在右；375px 學生頁 `scrollWidth` 等於視窗寬度（無水平捲動）。50 組的情境待使用者依 README 操作（10.3）。

## 10. 整合驗證與交付

- [x] 10.1 擴充 `core/tests/test_secrets.py`：輪詢、送出、老師操作與結果端點的回應中都不得出現測試時產生的密碼與金鑰；並檢查活動事件紀錄不含答案內容。驗證：測試通過。
- [x] 10.2 README：「目前完成」加入本 change；新增「搶答活動 Demo 流程」（匯入題目 → 學生分組 → 開始活動 → 開放 → 送出 → 結束 → 下一題 → 結束活動），並註明 Demo 期間不要重新啟動伺服器（重新啟動的處理在 `activity-extras`，design Risks）；彙整 7.4、8.3、9.2、9.3、9.4 的人工驗證清單為一節。驗證：依 README 從全新資料庫完成整個 Demo 流程。
- [ ] 10.3 執行 `python manage.py test` 與 `openspec validate buzzer-activity-core --strict`，記錄結果；交由使用者依 README 人工驗證清單操作。驗證：自動測試全數通過，使用者回報人工驗證結果。
  - 自動驗證結果（2026-11-26）：`python manage.py test` 394 個測試全數通過；`openspec validate buzzer-activity-core --strict` 通過。待使用者依 README「人工驗證清單（buzzer-activity-core）」操作並回報。
- [ ] 10.4 經使用者確認後在本 branch commit；再經確認後推送，並提供 PR 標題與內容（說明對應 SpecKit 002、004 P1、007，結尾附 Claude Code 標記）供使用者在 GitHub 網頁建立 PR。驗證：使用者在 GitHub 上看到該 PR。

## Workflow follow-up

- PR 合併後執行 archive，讓 `activity-control`、`activity-monitor`、`student-buzzer`、`answer-countdown`、`live-sync` 進入 `openspec/specs/`，並把 `teacher-navigation`、`group-management`、`user-auth` 的修改套用到主規格。
- `activity-extras` 以本 change 的 `QuestionRound.voided` 與 `number` 實作重新開放、以 D5 的資料為基礎處理伺服器重新啟動，並加入在線人數。
