# Proposal：答案寫回 Google 試算表＋活動結果匯出 CSV

## Why

前三個 change 已經能匯入學習單、進行搶答並保存每題的結果，但結果只留在系統裡：老師無法把搶答成功的答案放回原學習單帶全班檢討，也沒有可以帶走的結果檔。本 change 補上課程要求的「學習單以 Google Sheets 線上讀寫」的寫回部分，以及不依賴 Google 帳號的 CSV 匯出，對應 SpecKit 組的 `005-sheets-writeback-csv-export`（F10＋F11），依 `foundation-auth-groups` design D1 的 change 規劃排在第 4 個。

## What Changes

- 「搶答活動」畫面（`/teacher/`）新增「寫回 Google 試算表」與「匯出結果 CSV」兩個入口：活動任何階段（等待開放、作答中、已結束、活動結束）都可使用，活動結束摘要下方也醒目顯示；從未有活動時停用並說明「尚無搶答活動結果可寫回或匯出」。兩者都只處理**最近一場活動**中**已結束且未作廢**的輪次結果。
- **寫回 Google 試算表**（F10）：
  - 一律先預覽：系統讀取本場活動開始時記錄的試算表與分頁，依試算表上的標註找出每個作答格**目前**的位置，列出每題每小題的作答格、搶答成功組別、將寫入的答案、目前內容與狀態（空白／將覆蓋／已是相同內容／找不到標註／標註重複，被隱藏的格子另外標示），以及不寫入的題目與原因（無組別送出、未開放、作答中）。
  - 只寫入搶答成功組別（順位 1）的答案文字本身，不加組名；題組各小題寫入各自的作答格；以純文字寫入，`=`、`+`、`-`、`@` 開頭也不會變成公式或數字。
  - 有作答格已有內容時，老師必須整批選擇「全部覆蓋」或「略過已有內容的格子」；內容已相同的格子不重複寫入。
  - 找不到標註的作答格預設不寫入，老師可逐項勾選「寫入匯入時的位置」；但**匯入時的位置目前是本系統標註的其他格子（例如另一題的作答格或題目格）時不提供勾選**，並說明原因（本專案新增的規則，見下方「與 SpecKit 的差異」）。標註重複的作答格一律略過；本場所有作答格都找不到標註時，提示可能不是本場活動的學習單。
  - 確認寫回時重新讀取試算表並比對；預覽後作答格或搶答結果有任何變動就整批不寫入並指出變動的題目。寫入以單一批次完成，全部成功或全部不寫入；重複確認只寫一次。
  - Google 錯誤（未連結、授權失效、沒有編輯權限、試算表或分頁不存在、受保護範圍、逾時、超過使用量上限）一律以清楚訊息說明且不寫入任何格子；受保護範圍會指出是第幾題的作答格。
- **匯出結果 CSV**（F11）：下載「搶答結果_YYYYMMDD-HHmm.csv」，8 個欄位（題號、小題、題目狀態、組別、搶答順位、是否搶答成功、送出時間（秒）、答案），每個參與組別、每個小題一列，作答中與未開放的題目各一列；不含任何學生姓名、學號或帳號。UTF-8 with BOM、CRLF，含逗號、雙引號、換行的欄位以雙引號包住；只對以 `=`、`@` 開頭的內容加上 `'`，`+`、`-` 開頭維持原樣。匯出不需要 Google 帳號。
- 系統記錄每次寫回（成功或失敗原因）與匯出的計數，不含答案內容、試算表內容或授權資訊。
- **與 SpecKit 的差異**（需告知 SpecKit 組）：
  - 新增「匯入時的位置目前是本系統其他標註格時不可勾選」（使用者 2026-11-26 決定），避免把答案寫進別題的格子或同一格寫兩次。
  - 學生直接呼叫寫回或匯出時顯示「此功能僅限老師使用」（沿用 change 1～3 的文字），而不是 SpecKit 005 的「權限不足」。
- 不在範圍內：寫回或匯出更早的歷史活動（SpecKit 已移除 F12）、寫回非搶答成功組別的答案、題目結束時自動寫回、判斷對錯；SpecKit 憲章要求的 PlantUML 設計圖（005 FR-028，與 change 3 相同不做）；SpecKit 為「沒有記錄來源試算表的活動」設計的錯誤（本專案每場活動開始時都會記錄寫回目標）。

## Capabilities

### New Capabilities

- `answer-writeback`：把最近一場活動中每題搶答成功組別的答案寫回本場學習單——入口與時機、預覽內容與項目狀態、覆蓋選擇、找不到或重複標註的處理、寫入前重新比對、單一批次純文字寫入、重複確認、Google 錯誤處理、寫回結果、紀錄與只限老師。
- `result-export`：匯出最近一場活動的結果 CSV——入口、欄位與資料列、排序、只讀有效輪次、不含學生個資、檔案編碼與跳脫、防公式注入、檔名、不依賴 Google 帳號、紀錄與只限老師。

### Modified Capabilities

- `google-sheets-integration`：「依標註定位作答格」與「寫入指定格子」改由 `answer-writeback` 提供老師操作的畫面（移除「本 change 不提供老師操作寫回的畫面」）；「寫入指定格子」明訂單一批次、純文字寫入，並新增讀取目前使用者不能編輯的受保護範圍，用來在寫入前指出被保護的作答格。

`teacher-navigation` 不修改：入口位置已寫在 `answer-writeback`、`result-export` 的「入口」需求中，避免與平行進行、同樣會改動搶答活動頁的 `activity-extras` 修改同一條需求。

## Impact

- **程式碼**：新增 Django app `results`（最近一場活動有效結果的讀取、寫回預覽與確認、CSV 產生、寫回／匯出紀錄、三個端點）、`templates/results/` 與一支原生 JavaScript（寫回對話框、CSV 下載）；`google_sheets` 的格子讀取加上受保護範圍、`FakeGoogle` 加上受保護範圍與寫入失敗的模擬；`activities` 的老師頁樣板只加入入口與對話框的 include（不改 `activities` 的 Python 程式與資料表）。
- **相依套件**：不新增（CSV 以 Python 標準函式庫產生）。
- **環境變數**：不新增；寫回沿用 change 2 的 Google 設定與老師的 Google 帳號連結，匯出完全不需要 Google。
- **資料庫**：新增 `results` 的 migration（只有一張寫回／匯出紀錄表）；不修改既有資料表，因此與平行進行的 `activity-extras` 不會有 migration 衝突。
- **相依 change**：讀取 `buzzer-activity-core` 的活動、輪次（含 `voided`）、參與組別、送出與寫回目標（`Activity` 的試算表欄位、`ActivityQuestionPart.answer_cell`），以及 `sheets-question-import` 的 `SheetsService.read_sheet`、`codec.locate`（找到／找不到／重複）與 `write_cells`。`activity-extras` 加入重新開放後，作廢的輪次自動不會出現在寫回與匯出中。
- **對齊來源**：SpecKit 組 repo `Ennn-1023/SE_project` 的 `main` 分支（commit `a47c8dd`）`specs/005-sheets-writeback-csv-export/`（spec 含 Clarifications、data-model、research R3～R14、contracts 的 `csv-format.md`、`ui-routes.md`、`openapi.yaml`），以及 commit `c039c4b`（受保護範圍的錯誤指出題號）；畫面文字對照 SpecKit 的 `WritebackPreviewDialog.tsx`、`WritebackResultPanel.tsx`、`ExportCsvButton.tsx` 與 `writebackService.ts`。
