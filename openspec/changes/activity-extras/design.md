# Design：活動加強功能（重新開放題目、伺服器重新啟動後的恢復、各組在線人數）

## Context

- 動機與範圍見 `proposal.md`；行為規格見 `specs/`（修改 `activity-control`、`activity-monitor`、`student-buzzer`、`live-sync`）。
- 專案層級決定沿用 `foundation-auth-groups` design D1：Django 5.2、SQLite（`transaction_mode = "IMMEDIATE"`、WAL）、伺服器端樣板、只在本機以 `runserver` 執行、即時同步採每 0.5 秒輪詢。
- 建立在 `buzzer-activity-core`（change 3，已合併並封存）之上，直接沿用：`QuestionRound` 的 `number`、`voided` 與「每題至多一個已結束且未作廢的輪次」部分唯一限制、`ActivityQuestion.current_round`、`RoundParticipant`、`Submission`；服務層的 IMMEDIATE 交易與到期結算（change 3 D4、D5）；送出表單已帶的 `round` 欄位（change 3 D6，用來辨識過期畫面）；輪詢的 `version` 雜湊與 `data-keep`（change 3 D9）；輪詢不寫 session、不寫資料庫（change 3 D10）；`activities.clock.now()`（change 3 D14）。
- 對齊來源：SpecKit `main` 分支 commit `a47c8dd`（2026-11-26 確認與 `main` 相同）的 004（FR-007a、FR-022、FR-026、FR-029、research R5／R10、data-model §2、前端 `OpenQuestionForm`、`ResultBoard`、`ActivityStartPanel`、`ActivityControlPage`）、002（FR-020a、SC-008）、005（FR-002、FR-019）。
- 使用者在規劃時決定的四件事：重新啟動以「`runserver` 啟動時檢查」偵測（D4）；啟動時已過結束時間但尚未結算的題目也一律取消（D5）；在線判定為最近 5 秒內有輪詢（D6）；在線人數照 SpecKit 顯示，但查看已結束題目結果的對話框不顯示（D7）。
- `sheets-writeback-csv-export`（change 4）同時在 `activities` 開發，兩者都會修改 `activities/services.py`、`views.py`、`urls.py`、老師活動頁樣板與 README（D9）。

## Goals / Non-Goals

**Goals：**

- 重新開放、重新啟動恢復、在線人數的可觀察行為與 SpecKit 004／002 相同。
- 不新增資料表、不新增套件；只修改活動事件類型欄位。
- 輪詢維持唯讀（不寫 session、不寫資料庫）。
- 對共用檔案的修改集中且小，新邏輯放在新模組，降低與 change 4 合併時的衝突。

**Non-Goals：**

- 作答中延長或縮短時間（SpecKit 004 FR-009a 明訂不提供）。
- 「等待開放」畫面的各組在線清單（SpecKit 沒有，使用者決定不加）。
- `runserver` 以外的伺服器（gunicorn 等）的重新啟動偵測：本專案只在本機以 `runserver` 執行（D1）。
- 瀏覽器自動化測試：畫面互動列入 README 人工驗證清單（與 change 3 相同）。

## Decisions

### D1. 分工與新模組

```text
activities/
  recovery.py                       # 重新啟動恢復 recover_after_restart()、老師提示 restart_notice()（D4、D5）
  presence.py                       # 在線記錄 touch()、online_by_group()、reset()（D6）
  management/commands/runserver.py  # 伺服器行程開始服務前執行恢復（D4）
  migrations/0002_reopen_restart_event_types.py  # 事件類型（D8）
  services.py      # 新增 reopen_question；開放共用 _open_round；結束新一輪時作廢舊輪；有效結果的讀取規則（D2、D3）
  views_model.py   # 老師畫面加入提示、在線人數、結果對話框的重新開放表單資料（D5～D7）
  views.py、urls.py# 重新開放端點；學生頁與學生輪詢記錄在線（D2、D6）
templates/activities/  # _start_panel、_group_rows、_result_board、_teacher_region 加上在線、提示與重新開放表單
static/js/teacher-activity.js  # 對話框中的操作表單也以 fetch 送出（D2）
buzzer/settings.py     # INSTALLED_APPS 把 activities 移到 django.contrib.staticfiles 之前（D4）
```

- 依賴方向不變：`recovery`、`presence` 只被 `activities` 自己的 view、view model 與指令呼叫。

### D2. 重新開放：新輪次在開放時建立，舊輪次在新輪次結束時才作廢

- `reopen_question(teacher, question_id, raw_seconds, confirmed)` 與 `open_question` 共用同一個 `_open_round()`：`current_round + 1`、狀態改為作答中、建立 `QuestionRound`（新的 `number`、`opened_at`、`ends_at`）、依當下重新計算 `RoundParticipant`、活動進入作答中、寫入事件。開放與重新開放只差在檢查與事件類型。
- 檢查順序（都在 IMMEDIATE 交易內，先到期結算）：
  1. 秒數（與開放相同，`作答秒數須為 5～600 的整數`）。
  2. 沒有未結束的活動 → 與開放相同的拒絕訊息。
  3. 作答中：同一題 → 視為成功、不改資料（冪等，連點或兩個裝置同時確認只開一輪）；其他題 →「目前第 X 題作答中，請先結束搶答再開放其他題目」。
  4. 題目不是已結束 →「只有已結束的題目可以重新開放」「未開放的題目請按「開始搶答」」。
  5. 未帶確認（`confirm=1`）→「重新開放會取代本題目前的結果」「請確認後再送出」（與 SpecKit 的 `REOPEN_NOT_CONFIRMED` 相同；畫面上的表單在使用者按下確認視窗的「確定」後才送出，所以一定帶有確認）。
- 一般開放遇到已結束的題目改為拒絕「第 N 題已結束」「如需重答請使用「重新開放」」（SpecKit `QUESTION_ALREADY_CLOSED`）。
- **作廢時機（SpecKit 004 research R5）**：重新開放時不作廢舊輪；新一輪結束時，`_close_round()` 在同一個交易內先把該題其他「已結束且未作廢」的輪次標為作廢，再寫入新一輪的結束時間與原因。時間到、手動結束與結束活動三條路徑都經過 `_close_round()`，所以都會作廢。先作廢再結束，因此不會違反「每題至多一個已結束且未作廢的輪次」的部分唯一限制。
  - 理由：重新開放後伺服器重新啟動時，只要刪掉新一輪就能恢復原結果，不需要「反作廢」（D5）。
- 事件：`QUESTION_REOPENED`，`detail` 為「秒數;被取代的成功組號」，無人送出為 `-`（例如 `30;2`、`60;-`），不含答案。
- 確認視窗文字由伺服器產生：「重新開放會取代第 N 題目前的結果（第 g 組搶答成功），確定重新開放？」，無人送出時括號內為「無人送出」（SpecKit `OpenQuestionForm` 的文字）。

**畫面**（SpecKit `ActivityControlPage`、`contracts/ui-routes.md`）：

- 題目清單中已結束的題目維持「查看結果」；結果對話框在活動處於等待開放或已結束時，於結果下方加上重新開放表單：題目、`confirm=1`、作答秒數欄位（預設 60）與「重新開放」（次要按鈕 `btn--secondary`）。作答中與活動結束時不加。主要區的開放表單仍只能選未開放的題目（與 SpecKit 相同）。
- 結果對話框不在輪詢區塊內，原本的 `teacher-activity.js` 只處理輪詢區塊內的表單。把送出處理抽成一個函式，同時掛在輪詢區塊與對話框上；對話框中的操作成功後關閉對話框並立即輪詢，失敗時錯誤顯示在對話框內（對話框為 modal，背後的錯誤區看不到）。
- 新端點 `POST /teacher/activity/reopen/`（`question`、`seconds`、`confirm`），與其他老師操作相同：`poll_endpoint(TEACHER, poll=False)`、回傳 JSON。

### D3. 有效結果的讀取規則

- 有效結果＝**狀態為已結束的題目**中，未作廢的已結束輪次。重新開放後作答中的題目，舊輪尚未作廢，但題目狀態是作答中，因此不提供任何一輪（SpecKit 005「重新開放後題目作答中：不寫回、CSV 不含任何輪次的送出」）。
- `question_result()` 在題目不是已結束時回傳 `None`；`winners_by_question()` 只計算已結束的題目。結果對話框端點因此對重新開放作答中的題目回 404「這一題還沒有結果」。
- change 4 的寫回與匯出必須使用同一規則（D9）。

### D4. 重新啟動的偵測：自訂 `runserver`，在伺服器行程開始服務前執行恢復（使用者選擇）

- `activities/management/commands/runserver.py` 繼承 `django.contrib.staticfiles` 的 `runserver` 指令（保留開發時提供靜態檔的行為），覆寫 `inner_run()`：先呼叫 `recovery.recover_after_restart()`，有取消作答時在主控台印出一行說明，再呼叫原本的 `inner_run()` 開始服務。
- `inner_run()` 只在「真正接受請求的行程」執行：自動重新載入時是子行程（每次修改程式碼都會產生新的子行程，視為重新啟動），`--noreload` 時是唯一的行程；自動重新載入的父行程只監看檔案，不會執行。`migrate`、`test`、`shell`、`check`、`init_teacher` 等指令都不會執行 `runserver` 的 `inner_run()`，因此不會誤觸發。
- 恢復在開始服務之前完成，所以重新啟動後不會有任何請求看到「作答中」的舊狀態。
- Django 以 `INSTALLED_APPS` 中排在前面的 app 的同名指令為準，`django.contrib.staticfiles` 本身也有 `runserver`，因此把 `activities` 移到 `django.contrib.staticfiles` 之前。`activities` 沒有自己的樣板或靜態檔資料夾（都在 repo 根目錄），順序調整不影響樣板與靜態檔的搜尋。以測試確認 `runserver` 指令來自 `activities`。
- 資料表尚未建立（還沒 `migrate`）時，恢復遇到資料庫錯誤就略過，讓 `runserver` 照常顯示「尚有 migration 未套用」的提示。

*替代方案*：(B) 每個伺服器行程產生隨機識別碼、開放題目時記在輪次上，請求時比對 —— 不依賴啟動指令，但要新增欄位與 migration，且每次輪詢多一次比對，使用者選擇 A。(C) 在 `AppConfig.ready()` 中檢查 —— 每個管理指令（含 `migrate`、`test`）都會執行，自動重新載入時父子行程各執行一次，Django 也不建議在 app 初始化時查詢資料庫，不採用。

### D5. 恢復的步驟與老師提示

`recover_after_restart()` 在一個 IMMEDIATE 交易內：

1. 找出未結束且在作答中的活動；沒有就結束（等待開放、已結束、活動結束、沒有活動都不變）。
2. **不先到期結算**：已過結束時間但尚未結算的題目也取消（使用者決定，與 SpecKit「啟動時讀到作答中就取消」相同）。
3. 刪除目前這一輪（連帶刪除其送出、各小題答案與參與組別）：SpecKit 002 SC-008 要求「作答中題目的送出 0 筆殘留」。
4. 題目 `current_round − 1`（下一次開放重新使用同一個輪次編號，`(question, number)` 唯一限制仍成立）；若該題還有未作廢的已結束輪次（重新開放的題目）則狀態恢復為已結束，否則為未開放。因為舊輪要到新輪結束時才作廢（D2），這裡不需要反作廢。
5. 活動回到等待開放、清除目前題目，寫入 `RESTART_CANCELLED` 事件（無操作者，`question` 為該題，`detail` 為 `CANCELLED` 或 `RESTORED`）。
6. 回傳被取消的題目與類型，供指令印出。

- 開放該輪時寫入的 `QUESTION_OPENED`／`QUESTION_REOPENED` 事件保留，事件紀錄因此可看出「開放 → 重新啟動取消」。
- **老師提示不另存欄位**：`restart_notice(activity)` 在活動的最後一筆事件是 `RESTART_CANCELLED` 時，依 `detail` 產生「伺服器重新啟動，第 N 題作答已取消，可重新開放」或「伺服器重新啟動，第 N 題重新作答已取消，保留原結果」，否則為空。恢復後活動在等待開放，老師下一次會改變狀態的操作（開放、重新開放、結束活動）一定寫入新事件，提示自然消失，與 SpecKit「下一次操作後清除」相同；等待開放時不可能發生時間到或回到等待畫面，不會誤清除。提示放在 `teacher_view` 中，所以會進入 `version`，所有老師裝置一致。
- 學生畫面沒有提示：重新連線後依活動階段顯示「等待老師開放題目」；送出紀錄已刪除，不會再顯示「本組已送出」。`data-keep` 只在替換區塊的當下暫存（change 3 D9），等待畫面沒有作答框，舊內容不會帶到之後重新開放的同一輪。

### D6. 在線人數：記憶體中的最後輪詢時間（使用者選擇 5 秒）

- `presence.py` 以模組層級的字典 `{學生 id: 最後一次請求的時間}` 加上 `threading.Lock` 記錄；學生搶答頁（首次載入）與學生輪詢端點各呼叫一次 `touch(student)`。時間取自 `activities.clock.now()`，測試可控制。
- `online_by_group()`：取出最近 5 秒內有請求的學生 id（同時清掉過期的項目），以一次查詢依學生「目前」的 `group_number` 計數；未分組的學生不計入。同一學生多分頁或多裝置只有一個鍵，自然只算 1 人。
- 為什麼放在記憶體：輪詢必須維持唯讀（change 3 D10）；`runserver` 是單一行程多執行緒，執行緒共享記憶體。重新啟動後字典為空，學生的下一次輪詢（0.5 秒內）就會恢復。
- 5 秒的效果：關閉搶答頁後約 5～5.5 秒顯示「離線」（老師畫面每 0.5 秒輪詢），符合 10 秒內反映；可容忍偶發的輪詢逾時（2 秒）與背景分頁每秒一次的節流。瀏覽器對隱藏超過 5 分鐘的分頁約每分鐘才執行一次計時器、手機切到其他 App 會暫停，這些學生會顯示為離線，切回畫面後 1 秒內恢復（README 註明）。
- 只有老師畫面讀取在線人數；`student_view` 不含任何在線資料（`activity-monitor`「監控資料只提供給老師」）。

### D7. 在線人數與提示的畫面

- 開始活動面板：「第 n 組：m 人（在線 k）」（SpecKit `ActivityStartPanel`）。
- 作答中監控看板與主要區的結果看板：每個組別列（已送出與未送出都有）加上「在線 x／y」或「離線」，y 為該組目前人數（SpecKit `ResultBoard` 的 `OnlineBadge`，人數以目前組別計算）。
- 查看已結束題目結果的對話框：不顯示在線人數（對話框內容不會即時更新，使用者決定）。`result_board()` 加上參數決定是否附帶在線資料。
- 在線人數進入老師畫面的 `version`：有學生上線或離線時老師區塊會替換，正在輸入的作答秒數由 `data-keep` 保留（change 3 D9）。
- 重新啟動提示：老師輪詢區塊主要區最上方 `<p class="status" role="status">`。

### D8. 資料庫：只修改活動事件類型

- `ActivityEvent.Type` 新增 `QUESTION_REOPENED`（重新開放題目）、`RESTART_CANCELLED`（重新啟動取消作答），與 SpecKit 004 data-model §1.9 同名；兩者都是 17 個字元，超過原本的 `max_length=16`，改為 20。
- migration 命名為 `0002_reopen_restart_event_types`（描述內容，方便與 change 4 的 migration 區分）。只有 `AlterField`，不新增資料表或欄位。

### D9. 與 change 4（sheets-writeback-csv-export）並行

- **讀取規則**：寫回與匯出只讀「狀態為已結束的題目」的未作廢已結束輪次（D3）。只檢查 `voided=False` 而不檢查題目狀態，會在重新開放作答中讀到舊輪。規劃完成後在 session 共用筆記資料夾留下說明給 change 4。
- **共用檔案**：`services.py` 只新增 `reopen_question`、`_open_round` 與修改 `_close_round`、`question_result`、`winners_by_question`、一般開放的訊息；`views.py`、`urls.py` 只新增一個端點與兩行 `touch()`；樣板只加區塊。
- **migration**：兩個 change 都可能新增 `activities/0002_*`，也都可能修改 `ActivityEvent.Type`。若 change 4 先合併，本 branch 先合併 `main`，把本 change 的 migration 改為依賴 change 4 的最後一個 migration（必要時重新編號），合併兩邊的事件類型，再執行全部測試。

### D10. 測試策略

- 時間一律以 `activities.clock.now()` 的替身控制（change 3 的 `FakeClock`）。
- 重新開放（服務層）：確認、狀態與階段檢查的每一種拒絕、秒數、冪等（連點）、兩個執行緒同時重新開放只產生一個新輪次（`TransactionTestCase`）、三種結束原因都會作廢舊輪、新一輪結束後結果與勝出組只來自新一輪、作答中 `question_result()` 為 `None` 且清單狀態為作答中、各組可重新送出、表單送來的舊 `round` 被拒、事件內容。
- 重新啟動：`recover_after_restart()` 在第一次開放、重新開放、已過結束時間未結算、等待開放／已結束／活動結束／沒有活動各情況的結果；送出 0 筆殘留；之後再開放同一題可送出；老師提示的兩種文字與下一次操作後消失。指令：`runserver` 來自 `activities`、`inner_run()` 先恢復再呼叫原本的實作（以 mock 取代原本的 `inner_run`），`migrate`、`check` 等指令不呼叫恢復。
- 在線人數：時間邊界（4.9 秒在線、5 秒離線）、多分頁算 1、依目前組別計數、未分組不計、開始活動面板與看板的文字、對話框沒有在線文字、學生的頁面與輪詢回應不含「在線」。每個相關測試前後呼叫 `presence.reset()`，避免測試之間互相影響。
- 畫面與端點：重新開放端點的權限（學生 403、未登入 401）、對話框中重新開放表單只在等待開放／已結束出現、確認文字。
- 機敏資料：`core/tests/test_secrets.py` 擴充為也掃描重新開放端點的回應。
- 畫面互動（對話框中的重新開放、實際重新啟動 `runserver`、在線人數 10 秒內變化）列入 README 人工驗證清單。

## Risks / Trade-offs

- [只有 `runserver` 會執行恢復] → 本專案只在本機以 `runserver` 執行（D1）；README 的啟動方式只有 `runserver`。
- [同一個資料庫同時跑兩個 `runserver`，後啟動者會取消前者作答中的題目] → README 註明一次只啟動一個伺服器。
- [時間到時全班都沒開畫面、之後又重新啟動，已送出的答案會被捨棄] → 使用者決定與 SpecKit 相同一律取消；老師會看到提示並可重新開放。
- [背景分頁或手機切到其他 App 時顯示為離線] → 使用者接受；README 註明。
- [重新啟動後在線人數暫時為 0] → 學生的下一次輪詢（0.5 秒內）即恢復。
- [與 change 4 修改同一個 app，可能在 `services.py`、`ActivityEvent.Type` 與 migration 編號上衝突] → 修改集中且小（D9），後合併者負責調整並重跑全部測試。
- [在線人數變化會讓老師區塊重新替換] → 只有上線或離線時才變化，作答秒數輸入由 `data-keep` 保留。

## Migration Plan

1. 新增 `activities/0002_reopen_restart_event_types`（只修改事件類型欄位），既有資料庫執行 `python manage.py migrate` 即可。
2. `INSTALLED_APPS` 調整順序不需要資料遷移。
3. 回滾：還原本 branch 的變更並刪除資料庫重建（本機示範用，沒有需要保留的正式資料）。
