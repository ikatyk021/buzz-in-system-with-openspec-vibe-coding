# Proposal：活動加強功能（重新開放題目、伺服器重新啟動後的恢復、各組在線人數）

## Why

`buzzer-activity-core` 完成了 SpecKit 004 的 P1 使用情境，但留下三件 SpecKit 已規定、本專案尚未提供的行為：已結束的題目無法重新作答（004 FR-007a）；伺服器在作答中重新啟動時，題目會照常繼續，與 SpecKit「捨棄該題送出、回到等待開放」不同，因此 README 目前要求 Demo 期間不要重新啟動伺服器（002 FR-020a、004 FR-026）；老師也無法在開放題目前確認各組是否已進入搶答頁（004 FR-022）。本 change 依 `foundation-auth-groups` design D1 的 change 規劃排在第 5 個（最後一個），對應 SpecKit 004 的 P2／P3 使用情境。

## What Changes

- **重新開放已結束的題目**：在「等待開放」或「已結束」時，老師從題目清單開啟已結束題目的結果對話框，設定作答秒數後按「重新開放」，確認「重新開放會取代第 N 題目前的結果（第 g 組搶答成功／無人送出），確定重新開放？」後該題開始新一輪：各組都可重新送出、看板從 0 組送出開始。新一輪結束時，舊一輪在同一個交易內標記為作廢；之後看板、學生結果揭曉、題目清單、寫回與匯出都只讀新一輪，舊一輪保留在系統紀錄中。重新開放期間該題視為作答中，不提供任何一輪的結果。
- 直接以「開始搶答」開放已結束的題目仍被拒絕，訊息改為提示使用「重新開放」。
- **伺服器重新啟動後的恢復**：每次 `runserver` 的伺服器行程開始接受請求之前（含修改程式碼觸發的自動重新載入），檢查是否有作答中的題目；有則捨棄該輪所有送出、活動回到「等待開放」，該題回到「未開放」（重新開放的題目則恢復為原本的有效結果）。老師畫面顯示「伺服器重新啟動，第 N 題作答已取消，可重新開放」或「伺服器重新啟動，第 N 題重新作答已取消，保留原結果」，直到老師下一次操作；學生畫面回到「等待老師開放題目」。已過結束時間但尚未結算的題目同樣取消（使用者決定）。`migrate`、`test`、`shell` 等其他管理指令不會觸發。README 移除「Demo 期間不要重新啟動伺服器」的提醒。
- **各組在線人數**：學生搶答頁每次向伺服器取得狀態時，伺服器在記憶體中記下該學生最後一次請求的時間（不寫入資料庫），5 秒內有請求就算在線（使用者決定），同一學生多個分頁或裝置算 1 人，依學生目前的組別計數，上線與離線在 10 秒內反映到老師畫面。開始活動面板顯示「第 n 組：m 人（在線 k）」，作答中看板與目前題目的結果看板每個組別列顯示「在線 x／y」或「離線」；查看已結束題目的結果對話框不顯示（內容不會即時更新，使用者決定）。在線人數只提供給老師。
- 活動事件紀錄新增「重新開放題目」（含秒數與被取代的結果，不含答案）與「重新啟動取消作答」。
- 不在範圍內：作答中延長或縮短時間（SpecKit 004 FR-009a 明訂不提供）；「等待開放」畫面的各組在線清單（SpecKit 沒有，使用者決定不加）；歷史活動瀏覽。

## Capabilities

### New Capabilities

（無）

### Modified Capabilities

- `activity-control`：開始活動面板加上各組在線人數；活動階段加入重新開放與重新啟動恢復的轉換；「已結束的題目不可再次開放」更名為「已結束的題目不可直接開放」，只禁止以一般開放重開並提示改用重新開放；新增「重新開放已結束的題目」「伺服器在作答中重新啟動」「重新啟動取消作答的老師提示」；「輪次與作廢」改為新一輪結束時作廢舊輪、作答中不提供結果；「老師操作不重複套用」與「活動事件紀錄」加入重新開放與重新啟動取消。
- `activity-monitor`：「查看已結束題目的結果」在可開放題目的階段提供重新開放；「監控資料只提供給老師」加入在線人數；新增「各組在線人數」。
- `student-buzzer`：「每組每題只能送出一次」改為每一輪一次、重新開放後可重新送出；「結果揭曉」只顯示有效輪次；「換題時不帶入上一題的狀態」涵蓋重新開放；新增「伺服器重新啟動後的學生畫面」。
- `live-sync`：「斷線提示與恢復」加入伺服器重新啟動期間的提示與恢復後的畫面。

## Impact

- **程式碼**：`activities` 新增 `recovery.py`（重新啟動恢復與老師提示）、`presence.py`（在線記錄）與 `management/commands/runserver.py`（啟動時執行恢復）；`services.py` 新增重新開放、在結束新一輪時作廢舊輪，並把「有效結果」限定為已結束題目的未作廢輪次；`views_model.py`、`views.py`、`urls.py` 加上重新開放端點、提示與在線人數；老師活動頁的樣板與 `teacher-activity.js` 加上對話框中的重新開放表單；`buzzer/settings.py` 的 `INSTALLED_APPS` 把 `activities` 移到 `django.contrib.staticfiles` 之前，讓自訂的 `runserver` 生效；README 更新 Demo 說明並新增本 change 的人工驗證清單。
- **資料庫**：新增 migration `activities/0002_reopen_restart_event_types`，只修改活動事件類型欄位（新增兩種類型、加長欄位），不新增資料表。
- **相依套件、環境變數**：不新增。
- **相依 change**：建立在 `buzzer-activity-core`（已合併）的輪次與作廢欄位上。`sheets-writeback-csv-export`（change 4）同時在 `activities` 開發：寫回與匯出必須只讀「狀態為已結束的題目」的未作廢已結束輪次（重新開放作答中的題目不提供任何一輪），兩者的 migration 都以 `0002` 起算，後合併者負責調整 migration 相依與合併 `ActivityEvent` 的類型。
- **對齊來源**：SpecKit 組 repo `Ennn-1023/SE_project` 的 `main` 分支（commit `a47c8dd`，2026-11-26 確認未變動）：`specs/004-activity-control-monitor/`（Clarifications 第 5 則、US2-8～9、US5-6、US6、FR-007a、FR-022、FR-026、FR-029、Edge Cases、research R5／R10、data-model §2、`contracts/ui-routes.md`，以及前端 `OpenQuestionForm`、`ResultBoard`、`ActivityStartPanel` 的文字）、`specs/002-student-buzzer/`（Clarifications、FR-020a、SC-008、重新啟動的 Edge Cases）、`specs/005-sheets-writeback-csv-export/`（FR-002、FR-019 與重新開放的 Edge Cases）。
