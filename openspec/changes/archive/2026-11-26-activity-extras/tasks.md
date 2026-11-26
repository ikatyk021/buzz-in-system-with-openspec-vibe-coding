# Tasks：活動加強功能

> 規格見 `specs/`，做法見 `design.md`（以 D1～D10 標示）。每個任務的驗證方式寫在該任務中。
> **實作前提**：使用者已審查本 change 的文件並明確指示開始實作。

## 1. 實作前的對齊

- [x] 1.1 比對 SpecKit `main` 最新的 `specs/002-student-buzzer/`、`specs/004-activity-control-monitor/`、`specs/005-sheets-writeback-csv-export/` 與本 change 依據的 commit `a47c8dd` 是否有差異；有差異時先與使用者討論再修改文件。驗證：在本任務下記錄比對結果（無差異，或已討論並更新的項目）。
  - 結果（2026-11-26）：GitHub API 回報 SpecKit `main` 仍為 `a47c8dd`，無差異。
- [x] 1.2 確認 `sheets-writeback-csv-export`（change 4）的進度：若已合併進 `main`，先把 `main` 合併到本 branch、執行 `python manage.py test`，並依 design D9 對齊 migration 相依與 `ActivityEvent.Type`；若尚未合併，確認其寫回與匯出的讀取規則符合 design D3。驗證：在本任務下記錄 change 4 的狀態與處理結果，既有測試全數通過。
  - 結果：change 4 尚未合併（`main` 仍為 `74d767c`，其 branch 沒有 commit，只有未 commit 的規劃文件）。其 design 以 `ActivityQuestion.status` 為準、`CLOSED` 才讀 `valid_closed_round()`，與 D3 相容；它新增 `results` app、不修改 `activities/*.py`、不在 `activities` 新增 migration，因此不會與 `0002_reopen_restart_event_types` 衝突，預期只在老師活動頁樣板與 README 有文字衝突。

## 2. 資料庫（activity-control）

- [x] 2.1 `ActivityEvent.Type` 新增 `QUESTION_REOPENED`、`RESTART_CANCELLED`，`type` 欄位 `max_length` 改為 20，新增 migration `activities/0002_reopen_restart_event_types`（design D8）。驗證：`python manage.py makemigrations --check --dry-run` 沒有未產生的變更；migration 只有 `AlterField`；`migrate` 成功。
  - 結果：`makemigrations --check` 回報 No changes detected；測試資料庫以全部 migration 建立成功。

## 3. 重新開放與有效結果（activity-control）

- [x] 3.1 把開放題目的共用部分抽成 `_open_round()`，新增 `reopen_question(teacher, question_id, raw_seconds, confirmed)`，依 design D2 的檢查順序回傳訊息，寫入 `QUESTION_REOPENED` 事件（`detail` 為「秒數;被取代的成功組號或 -」）；一般開放遇到已結束的題目改為「第 N 題已結束」「如需重答請使用「重新開放」」。驗證：測試涵蓋 `activity-control` 的「重新開放第 1 題」（服務層：新輪次編號、秒數、參與組別重新計算、活動作答中）、「未確認的重新開放請求」「重新開放未結束的題目」「重新開放的秒數不合法」「作答中重新開放另一題」「活動結束後再操作」（含重新開放）、「開放已結束的題目」（新訊息）、「連點」重新開放視為成功；change 3 中檢查舊訊息的測試改為新訊息後全數通過。
- [x] 3.2 `_close_round()` 在寫入新一輪的結束資料前，先把該題其他已結束且未作廢的輪次標為作廢（design D2）。驗證：時間到、手動結束、結束活動三種原因各有一個測試，結束後舊輪 `voided=True`、新輪未作廢、送出紀錄都還在；「重新開放後只有新一輪有效」；第一次開放的題目結束時不作廢任何輪次。
- [x] 3.3 有效結果的讀取規則（design D3）：`question_result()` 在題目不是已結束時回傳 `None`，`winners_by_question()` 只計算已結束的題目。驗證：測試「重新開放作答中不提供結果」（`question_result()` 為 `None`、清單狀態為「作答中」、「已完成 N／M 題」不含該題、結果對話框端點回 404）；「只讀取有效輪次」仍通過。
- [x] 3.4 並行測試（`TransactionTestCase`）：兩個執行緒同時重新開放同一題（design D10）。驗證：「兩個裝置同時重新開放」只產生一個新輪次、兩者都沒有例外、`ends_at` 為先處理者的值；連續執行 5 次皆通過。

## 4. 伺服器重新啟動後的恢復（activity-control、student-buzzer）

- [x] 4.1 `activities/recovery.py` 的 `recover_after_restart()`（design D5）：單一 IMMEDIATE 交易內取消作答中的輪次（不先到期結算）、刪除該輪與其送出、`current_round − 1`、題目恢復為已結束或未開放、活動回到等待開放、寫入 `RESTART_CANCELLED` 事件，回傳被取消的題目與類型。驗證：測試涵蓋「作答中重新啟動」（送出 0 筆殘留、第 1 題結果不變、再次開放後可送出且輪次編號重新使用）、「重新開放的題目作答中重新啟動」（恢復原結果、舊輪未作廢）、「已過結束時間但尚未結算」、「其他階段重新啟動」（等待開放、已結束、活動結束、沒有活動都不變）、「重新開放與重新啟動的事件」，以及 `student-buzzer`「已送出後伺服器重新啟動」的伺服器端內容（學生輪詢回應為等待開放、沒有「本組已送出」）。
- [x] 4.2 `restart_notice(activity)`（design D5）放進 `teacher_view`，老師輪詢區塊主要區上方顯示。驗證：測試「重新連線後看到提示」「重新開放的題目被取消」的兩種文字、「下一次操作後提示消失」（開放、重新開放、結束活動後都沒有提示），提示出現與消失時 `version` 改變；學生的頁面與輪詢回應不含提示文字。
- [x] 4.3 `activities/management/commands/runserver.py`：繼承 staticfiles 的 `runserver`，覆寫 `inner_run()` 先執行恢復、有取消時印出一行說明，資料庫錯誤時略過；`buzzer/settings.py` 把 `activities` 移到 `django.contrib.staticfiles` 之前（design D4）。驗證：測試 `get_commands()["runserver"] == "activities"`；以 mock 取代原本的 `inner_run()`，確認先恢復再服務；執行 `check` 與 `migrate` 指令時不呼叫恢復（「其他管理指令不視為重新啟動」）；既有的頁面、樣板與靜態檔測試全數通過。

## 5. 各組在線人數（activity-monitor、activity-control）

- [x] 5.1 `activities/presence.py`（`touch`、`online_by_group`、`reset`，5 秒、`threading.Lock`、時間取自 `clock.now()`），學生搶答頁與學生輪詢端點各呼叫一次 `touch()`（design D6）。驗證：測試 4.9 秒在線、5 秒離線、「同一學生多個分頁」算 1 人、依學生目前組別計數（改組後算在新組）、未分組與老師不計入；相關測試前後呼叫 `reset()`。
- [x] 5.2 老師畫面資料加入在線人數（design D7）：開始活動面板「第 n 組：m 人（在線 k）」、監控看板與主要區結果看板每個組別列「在線 x／y」或「離線」，結果對話框不帶。驗證：測試 `activity-control`「條件齊全」「學生進入搶答頁後在線人數更新」（`version` 改變）、`activity-monitor`「開啟與關閉搶答頁」「結果看板也顯示」「查看前一題結果時不顯示」，以及「學生取得活動資料」（學生的頁面與輪詢回應不含「在線」與「離線」）。

## 6. 老師畫面（activity-monitor、activity-control）

- [x] 6.1 重新開放端點 `POST /teacher/activity/reopen/`（`question`、`seconds`、`confirm`，`poll_endpoint(TEACHER, poll=False)`，回傳 JSON；design D2）。驗證：測試學生 403 且狀態不變、未登入 401、成功與每種拒絕的 JSON 內容。
- [x] 6.2 樣板：結果對話框在等待開放或已結束時加上重新開放表單（題目、`confirm=1`、作答秒數 60、「重新開放」次要按鈕、`data-op-confirm` 為伺服器產生的確認文字），作答中與活動結束時不加；開始活動面板、組別列的在線文字；重新啟動提示。驗證：測試 `activity-monitor`「作答中查看前一題」（沒有「重新開放」）、「從結果重新開放」（有秒數欄位與按鈕、確認文字含「第 2 組搶答成功」或「無人送出」）、「活動結束後只能查看」；既有的「可點擊元件至少 44px」「無水平捲動規則」測試仍通過。
- [x] 6.3 `static/js/teacher-activity.js`：送出處理同時掛在輪詢區塊與結果對話框上；對話框中的操作先確認、成功後關閉對話框並立即輪詢、失敗時錯誤顯示在對話框內並保留輸入（design D2）。驗證：依 README 人工驗證清單在瀏覽器操作「從結果重新開放」（確定與取消）、秒數錯誤顯示在對話框內。
  - 結果（實作者在內建瀏覽器操作，以暫存資料夾中的測試資料庫與隨機測試設定執行 `runserver`）：確認視窗文字為「重新開放會取代第 1 題目前的結果（第 1 組搶答成功），確定重新開放？」；取消時不送出、對話框保持開啟；秒數 4 的錯誤顯示在對話框內並標示欄位，主畫面錯誤區沒有出現；秒數 30 確定後對話框關閉、看板「已送出 0／3 組」從 00:29 倒數，學生畫面為空白作答區。另外實際停止並重新啟動伺服器（重新開放作答中→恢復原結果與提示）、修改程式碼觸發自動重新載入（第一次開放→未開放與提示）、同時執行第二個 `runserver` 時主控台先印出提示再開始服務；375px 對話框無水平捲動、「重新開放」高 44px。完整清單待使用者依 README 操作（7.3）。

## 7. 整合驗證與交付

- [x] 7.1 擴充 `core/tests/test_secrets.py`：重新開放端點與含重新啟動提示的老師輪詢回應中不得出現測試時產生的密碼與金鑰；事件紀錄（含重新開放與重新啟動取消）不含答案內容。驗證：測試通過。
- [x] 7.2 README：移除「Demo 期間不要重新啟動 `runserver`」的提醒，改為說明作答中重新啟動的處理、一次只啟動一個伺服器、背景分頁可能顯示離線；「目前完成」加入本 change；新增「人工驗證清單（activity-extras）」：重新開放（確認／取消、連點、兩個裝置同時、作答中查看前一題沒有重新開放、重新開放後學生空白作答區、新結果取代舊結果）、伺服器重新啟動（作答中停止並重新啟動 `runserver`、重新開放的題目、修改程式碼觸發自動重新載入、已結束階段重新啟動不變、執行 `migrate` 不影響作答）、在線人數（開啟／關閉搶答頁 10 秒內反映、兩個分頁算 1 人、開始活動面板、結果對話框沒有在線）。驗證：依 README 從全新資料庫完成 Demo 流程與清單中的伺服器重新啟動項目。
  - 結果：README 已更新（「目前完成」、Demo 流程第 9 步重新開放、注意事項改為重新啟動與在線人數的說明、一次只啟動一個 `runserver`、「人工驗證清單（activity-extras）」）。實作者以暫存資料夾中的全新資料庫（題目集以測試輔助函式建立，未經 Google 匯入）完成開始活動→開放→送出→結束→重新開放→停止並重新啟動、自動重新載入等項目（見 6.3）；含 Google 匯入的完整 Demo 流程待使用者操作（7.3）。
- [x] 7.3 執行 `python manage.py test` 與 `openspec validate activity-extras --strict`，記錄結果；交由使用者依 README 人工驗證清單操作。驗證：自動測試全數通過，使用者回報人工驗證結果。
  - 自動驗證結果（2026-11-26）：`python manage.py test` 453 個測試全數通過；`makemigrations --check` 無未產生的變更；`openspec validate activity-extras --strict` 通過。待使用者依 README「人工驗證清單（activity-extras）」操作並回報。
  - 人工驗證結果（2026-11-26）：使用者依 README 清單操作後回報驗證通過。
- [x] 7.4 經使用者確認後在本 branch commit；若 change 4 已先合併，先合併 `main`、處理衝突與 migration 相依並重跑全部測試（design D9）；再經確認後推送，並提供 PR 標題與內容（說明對應 SpecKit 004 P2／P3、002 FR-020a，結尾附 Claude Code 標記）供使用者在 GitHub 網頁建立 PR。驗證：使用者在 GitHub 上看到該 PR。
  - 結果（2026-11-26）：commit `9cef200` 推送到 `activity-extras`，使用者建立 PR #6 並合併（merge commit `93cae0e`）；當時 change 4 尚未合併，不需要先合併 `main`。之後 change 4 把含本 change 的 `main` 合併進它的 branch 再以 PR #7 合併（`9ca42a4`），封存在 `9ca42a4` 上進行。

## Workflow follow-up

- PR 合併後執行 archive，把 `activity-control`、`activity-monitor`、`student-buzzer`、`live-sync` 的修改套用到 `openspec/specs/`，確認「已結束的題目不可再次開放」已更名為「已結束的題目不可直接開放」；經使用者確認後 commit 並推送到 `main`。
