# Tasks：答案寫回 Google 試算表＋活動結果匯出 CSV

> 規格見 `specs/`，做法見 `design.md`（以 D1～D12 標示）。每個任務的驗證方式寫在該任務中。
> **實作前提**：使用者已審查並同意本 change 的文件，且明確指示開始實作。

## 1. 實作前的對齊

- [x] 1.1 比對 SpecKit `main` 最新的 `specs/005-sheets-writeback-csv-export/` 與本 change 依據的 commit `a47c8dd` 是否有差異；有差異時先與使用者討論再修改文件。驗證：在本任務下記錄比對結果（無差異，或已討論並更新的項目）。
  - 結果（2026-11-26）：GitHub compare `a47c8dd...main` 為 identical，無差異。
- [x] 1.2 確認 `activity-extras` 是否已合併進 `main`；已合併就先把 `main` 合併到本 branch 並執行 `python manage.py test`。驗證：在本任務下記錄結果（未合併，或合併 commit 與測試結果）。
  - 結果（2026-11-26）：`main` 仍為 `74d767c`，`activity-extras` 尚未合併；開 PR 前再檢查一次（7.5）。

## 2. Google 串接層的附加修改（google-sheets-integration）

- [x] 2.1 `GridSnapshot` 新增 `protected_areas`（預設空清單）與 `is_protected(ref)`；`gateway.GRID_FIELDS` 加上 `protectedRanges(...)`，`get_grid` 只保留不能編輯、不是只顯示警告的保護並扣除例外範圍（design D6）。驗證：HTTP 轉接器測試以虛構 JSON 涵蓋 0 起算／結尾不含的轉換、缺少邊界（整欄、整張分頁）、例外範圍、`warningOnly`、`requestingUserCanEdit`，並檢查請求的 `fields` 含 `protectedRanges`；涵蓋「讀出受保護範圍」scenario；change 2 的既有測試全數通過。
- [x] 2.2 `codec.annotated_cells(entries)` 與 `codec.set_labels(entries)`（design D6）。驗證：單元測試以 `encode` 產生的標註檢查每個題目格、作答格、共同題幹都列出正確的題目 key、小題與角色；插入列後位置跟著移動；`set_labels` 回傳題號。
- [x] 2.3 `FakeGoogle`：`protect(...)`、`get_grid` 回傳受保護範圍、`update_values` 寫到受保護格子時 403 拒絕且不寫入任何格子、記錄 `update_values` 的呼叫次數與內容（design D6）。驗證：`FakeGoogle` 的單元測試涵蓋上述行為；「只寫入指定格子」「以純文字寫入」scenario 以 `write_cells` 測試。

## 3. results app、紀錄與有效結果讀取

- [x] 3.1 建立 Django app `results`（加入 `INSTALLED_APPS`）與 `ExportEvent` 模型、migration（design D1、D9）。驗證：`python manage.py makemigrations --check` 無差異；migration 只依賴 `activities` 與 `accounts` 既有的 migration，`migrate` 不修改既有資料表。
- [x] 3.2 `results/reader.py`：`outcomes(activity)`（design D2），以 prefetch 一次查詢。驗證：單元測試涵蓋已結束（依順位的送出、未送出的參與組別、題組各小題答案、送出時間四捨五入）、作答中與未開放（不帶任何輪次，含作廢的舊輪次）、作廢輪次不被讀取、回傳資料不含送出者；查詢次數不隨題數增加（`assertNumQueries`）。

## 4. 匯出 CSV（result-export）

- [x] 4.1 `results/csv_export.py` 的 `neutralize`、`escape`、`encode` 與資料列產生（design D8）。驗證：表格式單元測試涵蓋 BOM、CRLF（最後一列之後也有）、逗號／雙引號／CR／LF 包覆與 `""`、`=`／`@` 加 `'`、`+`／`-`／Tab／CR 不加、先防注入再跳脫、中文、500 字答案；涵蓋「特殊字元」「等號與小老鼠開頭」「正負號開頭」scenario。
- [x] 4.2 匯出端點 `GET /teacher/activity/export.csv`：`poll_endpoint(TEACHER, poll=False)`、`Content-Type`、`Content-Disposition`（ASCII 後備檔名＋`filename*`）、回應前寫入 `CSV_EXPORTED` 紀錄（design D8、D9、D11）。驗證：端點測試涵蓋「範例檔案內容」（逐位元組比對）、「單題依順位排列」「題組每組每小題一列」「作答中、未開放與無人送出」「作廢輪次不出現」「重新作答中的題目」「沒有送出者資料」「檔名」（台灣時間）、「沒有 Google 帳號也能匯出」（未設定與未連結各一次）、「直接送出匯出請求但沒有任何活動」（404 JSON）、「匯出留下紀錄」（列數、不含答案）、「學生直接呼叫匯出」（403 JSON 不含 CSV 內容）、未登入回 401；列數等於 SC-007 公式。

## 5. 寫回服務（answer-writeback）

- [x] 5.1 `results/errors.py` 的 `WritebackError` 與寫回情境的訊息改寫（design D7）。驗證：單元測試逐一檢查每個 code 的訊息、修正方式與動作旗標，以及 `SheetsError` 的每個 code 改寫後的文字與 `answer-writeback`「寫回時的 Google 錯誤」一致。
- [x] 5.2 預覽 `preview(teacher)`：步驟 1～9、項目狀態判定、合併格正規化、隱藏標示、後備位置與不可勾選的三種原因、不寫入的題目、摘要（design D3）。驗證：以 `FakeGoogle` 測試「預覽列出寫入與不寫入的題目」「題組的預覽項目」「作答格已有內容」「已是相同內容」「作答格被隱藏」「插入列後寫入新位置」（預覽部分）「找不到標註」「匯入時的位置已是其他題的格子」（另含同一題其他小題的題目格、兩個後備位置相同）「標註重複」（兩格以上與同格衝突各一）「不是本場活動的學習單」「全部無人送出」（不呼叫 Google）「活動開始後重新匯入另一份學習單」「分頁被改名」「作答中也可以寫回」「只讀有效輪次」，以及從未有活動時的 404；預覽不呼叫任何寫入。
- [x] 5.3 `PreviewStore`（記憶體、每位老師一份、15 分鐘失效、鎖與全域寫入旗標，design D4）。驗證：單元測試涵蓋取代舊預覽、過期清除（以 `activities.clock.now()` 控制時間）、別的老師的預覽視為失效、寫入中的預覽不會被新預覽刪除。
- [x] 5.4 確認 `confirm(...)`：臨界區與輸入驗證、重新比對與結果指紋、寫入計畫、受保護範圍先檢查、寫入、結果、成功與失敗紀錄、失敗後回到可重試（design D5、D6、D9）。驗證：以 `FakeGoogle` 測試「全部覆蓋」「略過已有內容的格子」「未選擇覆蓋方式就送出」「勾選寫入匯入時的位置」（含未勾選與勾選後備位置有內容時需要覆蓋選項）「預覽後有人修改作答格」「預覽後搶答結果改變」「預覽已失效」「確認寫回成功」「公式與數字開頭的答案」「寫回不影響標註」（確認後 metadata 不變、重新匯入顯示「作答格已有內容」）「只寫入成功組別」「題組各小題寫入各自的作答格」「覆蓋與略過並存」「寫回留下紀錄」「寫回失敗也留下紀錄」，「直接送出不可勾選的項目」，以及全部已是相同內容時不呼叫寫入、勾選不屬於本預覽的 key 被拒且不寫入、不合法的 `mode` 被拒；每個測試都比對整份分頁內容，確認只有預期的格子改變。
- [x] 5.5 冪等與並行（design D4）。驗證：測試 `DONE` 後再次確認回傳同一份結果且不再寫入、`WRITING` 期間另一個確認得到「寫回進行中，請稍候」；以 `TransactionTestCase` 開多個執行緒同時確認同一份預覽，`update_values` 只被呼叫一次（「連點確認寫回」）。
- [x] 5.6 Google 錯誤（design D7）。驗證：預覽與確認各自注入未設定、未連結、授權失效（`invalid_grant`）、404、分頁被刪除、403 讀取、403 寫入、受保護範圍（先檢查，含多題與例外範圍）、受保護範圍在重新讀取後才加上（Google 403 拒絕）、逾時、429，檢查訊息與修正方式、「前往連結 Google 帳號」等動作、分頁內容完全不變、失敗紀錄的 code；涵蓋「尚未連結或授權已失效」「沒有編輯權限」「試算表或分頁被刪除」「作答格位於受保護範圍」「Google 逾時」（逾時後同一份預覽可再確認成功）。

## 6. 端點與畫面

- [x] 6.1 `results/urls.py`、`results/views.py`：預覽與確認端點（`require_POST`、`poll_endpoint(TEACHER, poll=False)`、JSON `{html}`／`{error, html, keep_preview}`），`buzzer/urls.py` 加入 include（design D10、D11）。驗證：端點測試涵蓋「學生直接呼叫寫回」（兩個端點都回 403 且回應不含答案、組名、試算表名稱，試算表不變）、未登入回 401 與登入網址、GET 回 405、缺少 CSRF 權杖被拒。
- [x] 6.2 樣板：`_toolbar.html`（從未有活動時停用並顯示說明）、`_save_panel.html`（「保存本場結果」）、`_preview.html`、`_result.html`、`_error.html`；在 `activities` 的 `_teacher_region.html`、`_summary.html`、`teacher.html` 加入 include 與對話框（design D10、D11）。驗證：樣板與端點測試涵蓋「從未有任何活動」（兩個入口）、各階段（等待開放、作答中、已結束、活動結束）都有兩個可按的按鈕、「活動結束摘要中的入口」、預覽片段的文字（目標、摘要、狀態文字、「（此格目前被隱藏）」「（空白）」、不寫入的題目、覆蓋選項只在需要時出現、後備位置的核取方塊或不可勾選的說明、標註重複的說明）、「答案含 HTML」（跳脫、無 `|safe`）、結果片段的文字與「開啟試算表」連結（`target="_blank"`、`rel="noopener"`）；`activities` 與 change 3 的既有測試全數通過。
- [x] 6.3 `static/js/result-export.js` 與 `app.css` 的樣式：對話框開關、載入中、確認按鈕的啟用條件、「寫回中…」與寫入期間不可關閉、保留預覽的錯誤、重新預覽、CSV 下載與「匯出中…」、錯誤顯示、401 導向登入頁；手機全螢幕、桌機置中、卡片與覆蓋外框（design D11）。驗證：既有的「觸控區 ≥ 44px」「無水平捲動規則」測試仍通過；README 人工驗證清單加入本節的互動與版面項目，實作者在瀏覽器以假資料逐項操作（記錄於本任務下），完整清單由使用者在 7.4 操作。
  - 結果（實作者在內建瀏覽器以 FakeGoogle 示範伺服器操作，2026-11-26）：預覽的答案 HTML 被跳脫、將覆蓋的卡片為珊瑚橘外框、長答案折行；未選覆蓋方式時「確認寫回」停用，勾選匯入時位置＋選「略過」後確認，結果「已寫回 4 格（3 題）；略過 1 格（已有內容 1）」；強制送出未選覆蓋方式時錯誤顯示在預覽上方、預覽保留；關閉後焦點回到入口按鈕；375px 時對話框全螢幕、頁面與對話框皆無水平捲動、按鈕高 44px。發現並修正：桌機寬度時對話框被撐滿整個高度（改為 `height: fit-content`）。CSV 端點回應 BOM、`text/csv`、台灣時間檔名（以 fetch 檢查，未實際下載檔案）。

## 7. 整合驗證與交付

- [x] 7.1 擴充 `core/tests/test_secrets.py`：寫回預覽、確認、匯出的回應與紀錄（含 `ExportEvent` 與 `results` logger 輸出）不含 Google 用戶端密鑰、加密金鑰、`FakeGoogle` 發出的權杖與授權碼、測試密碼；`ExportEvent` 不含答案文字。驗證：測試通過。
- [x] 7.2 效能測試（SC-009，design D12）：10 組 × 200 題 × 10 小題的合成活動，CSV 匯出與寫回預覽（`FakeGoogle`）各在 10 秒內完成，確認寫回只呼叫一次 `update_values`。驗證：測試通過並記錄實際秒數。
  - 結果（2026-11-26，FakeGoogle）：CSV 匯出 20,000 列 0.45 秒；寫回預覽 2,000 格 0.31 秒；確認寫回 0.40 秒，`update_values` 只呼叫 1 次。
- [x] 7.3 README：「目前完成」加入本 change；新增「人工驗證清單（sheets-writeback-csv-export）」：寫回（空白、覆蓋、略過、相同內容、插入列、刪除列後勾選後備位置、後備位置是其他題的格子、預覽後修改、題組、公式開頭答案、只有檢視權限、受保護範圍、中斷 Google 連結）、CSV（Excel 與 Google 試算表開啟、中文、逗號與換行、`=1+1`、`-5 度`、檔名、沒有學生姓名或學號）、權限、375px／1440px 版面；並註明作答格不要放公式、預覽在伺服器重新啟動後需要重新開啟（design Risks）。驗證：依 README 清單可從全新資料庫完成整個流程。
- [x] 7.4 執行 `python manage.py test` 與 `openspec validate sheets-writeback-csv-export --strict`，記錄結果；交由使用者依 README 人工驗證清單操作。驗證：自動測試全數通過，使用者回報人工驗證結果。
  - 自動驗證結果（2026-11-26）：`python manage.py test` 492 個測試全數通過（原有 394 個＋本 change 98 個）；`makemigrations --check` 無差異；`openspec validate sheets-writeback-csv-export --strict` 通過。使用者依 README「人工驗證清單（sheets-writeback-csv-export）」操作後回報驗證完成（2026-11-26）。
- [x] 7.5 經使用者確認後在本 branch commit；`activity-extras` 若已先合併，先合併 `main`、解決衝突並重跑 7.4；再經確認後推送，並提供 PR 標題與內容（說明對應 SpecKit 005 F10＋F11、與 SpecKit 的兩個差異，結尾附 Claude Code 標記）供使用者在 GitHub 網頁建立 PR。驗證：使用者在 GitHub 上看到該 PR。
  - 進度（2026-11-26）：已 commit（`3eefec3`）並推送到 `sheets-writeback-csv-export`。`activity-extras` 先合併（PR #6，`93cae0e`），已把 `main` 合併進本 branch：`README.md`、`accounts/tests/test_students.py`、`buzzer/settings.py` 的衝突皆為兩邊各自新增，保留兩邊內容；`results` 的 migration 只依賴 `activities` 0001，不受 0002 影響。測試改用 `services.reopen_question` 重新開放，並新增「重新作答時伺服器重新啟動 → 讀回原結果」的測試。合併後 552 個測試全數通過，兩個 change 的 strict 驗證皆通過。
  - 結果：合併後的 branch 推送為 `f0909ac`，使用者在 GitHub 建立並合併 PR #7（`9ca42a4`）。

## Workflow follow-up

- PR 合併且使用者告知後，在 `main` 執行 `openspec archive sheets-writeback-csv-export`，確認 `answer-writeback`、`result-export` 進入 `openspec/specs/`，`google-sheets-integration` 的兩條需求已更新；經使用者同意後 commit 並推送到 `main`。
- 請使用者告知 SpecKit 組本專案新增的「匯入時位置目前是其他標註格時不可勾選」規則。
