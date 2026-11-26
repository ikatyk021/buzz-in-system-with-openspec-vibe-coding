# Design：答案寫回 Google 試算表＋活動結果匯出 CSV

## Context

- 動機與範圍見 `proposal.md`；行為規格見 `specs/`（新增 `answer-writeback`、`result-export`；修改 `google-sheets-integration`）。
- 專案層級決定沿用 `foundation-auth-groups` design D1：Django 5.2、SQLite（IMMEDIATE、WAL）、伺服器端樣板＋原生 JavaScript、只在本機以 `runserver` 執行。D1 對本 change 的要求：不需要新的環境變數；匯出 CSV 不依賴 Google 帳號；防公式注入只處理 `=`、`@` 開頭。
- 可直接沿用的程式：
  - change 2（`sheets-question-import`）：`google_sheets.services.SheetsService` 的 `read_sheet`（一次取得分頁、格子文字、合併範圍、隱藏列欄與本系統 metadata）、`write_cells`（以分頁 ID 找目前名稱、`values:batchUpdate`、`valueInputOption=RAW`）、`_with_token`（401 時延續後重試一次）；`google_sheets.codec.locate`（`FOUND`／`NOT_FOUND`／`DUPLICATED`，只看 `qimport.row` × `qimport.col`）；`google_sheets.errors.SheetsError`（`code` ＋訊息＋修正方式）；`google_sheets.testing.FakeGoogle`；設定 `GOOGLE_CONFIGURED`。
  - change 3（`buzzer-activity-core`）：`Activity` 的寫回目標五個欄位（開始活動時一定會填，皆非空）、`ActivityQuestion`（`position`、`question_key`、`label`、`kind`、`status`、`current_round`）、`ActivityQuestionPart.answer_cell`（匯入當下位置）、`QuestionRound.voided`、`RoundParticipant`、`Submission.rank`、`SubmissionPart`；`activities.services` 的 `latest_activity()`、`valid_closed_round()`、`group_name()`、`question_title()`；`activities.views_model.elapsed_text()`（送出時間四捨五入到 0.1 秒）；`activities.clock.now()`；`core.permissions.poll_endpoint`（JSON 401／403）；老師頁的 `<dialog>`＋fetch 模式（結果對話框）。
  - change 1：`core/errors.py`（`UserError`、`UserErrorException`）、`static/css/tokens.css`／`app.css`、`core/tests/test_secrets.py`、`buzzer/settings_test.py`。
- 對齊來源：SpecKit `main`（commit `a47c8dd`）的 `specs/005-sheets-writeback-csv-export/`，以及 commit `c039c4b`（受保護範圍的錯誤指出題號）。畫面文字對照 SpecKit 的 `WritebackPreviewDialog.tsx`、`WritebackResultPanel.tsx`、`ExportCsvButton.tsx`、`ActivitySummary.tsx` 與 `writebackService.ts`。
- 與使用者確認過的決定（2026-11-26）：找不到標註的作答格，其匯入時位置目前是本系統其他標註所在的格子時不提供勾選（SpecKit 沒有這條規則，需告知 SpecKit 組）。
- 平行進行：`activity-extras`（change 5）同時在 `activities` app 加入重新開放、重新啟動後的恢復與在線人數。本 change 的邏輯放在新 app，對共用檔案只做少量的附加修改（D10）。

## Goals / Non-Goals

**Goals：**

- 以 Django 實作 SpecKit 005 的可觀察行為；訊息文字與 SpecKit 相同（「此功能僅限老師使用」除外，見 proposal）。
- 寫回與 CSV 共用同一份「最近一場活動的有效結果」讀取規則，作廢輪次與作答中題目的送出只在一個地方排除。
- 寫回全有或全無：確認前重新比對、受保護範圍先檢查、單一批次寫入；失敗時試算表不變。
- 不新增套件、不新增環境變數、不修改既有資料表；自動化測試完全不連網。

**Non-Goals：**

- 歷史活動的寫回或匯出（SpecKit 已移除 F12）。
- SpecKit 的 PlantUML 設計圖（005 FR-028）：與 change 3 相同不做；兩組只要求可觀察的行為一致。
- SpecKit 的 `WRITEBACK_NO_SOURCE`：本專案每場活動開始時都記錄寫回目標（change 3 design D3），不存在沒有來源的活動。
- 多行程部署：預覽只保存在單一行程的記憶體（D4），本專案只以 `runserver` 在本機執行。
- 瀏覽器自動化測試：對話框與下載的互動列入 README 人工驗證清單（與 change 1～3 相同做法）。

## Decisions

### D1. 新 app `results` 與分工

```text
results/
  models.py      # ExportEvent（export_events，D9）
  reader.py      # 最近一場活動的有效結果（D2；寫回與 CSV 共用）
  csv_export.py  # CSV 資料列、欄位編碼、檔名（D8）
  writeback.py   # 寫回預覽、記憶體預覽、確認、重新比對、寫入計畫（D3～D6）
  errors.py      # 寫回情境的錯誤訊息（D7）
  views.py、urls.py
templates/results/   # _toolbar.html、_save_panel.html、_preview.html、_result.html、_error.html
static/js/result-export.js  # 寫回對話框與 CSV 下載（D11）
```

- 依賴方向：`results` → `activities`（只讀模型與查詢函式）、`google_sheets`（`SheetsService`、`codec`、`errors`）。`activities` 與 `google_sheets` 都不 import `results`；`activities` 的樣板只 include `results` 的樣板片段。
- 放在新 app 而不是 `activities/writeback.py`：紀錄表（D9）需要 migration，放在 `results` 就不會與 `activity-extras` 在 `activities` 新增的 migration 編號衝突；也讓 `activities` 的 Python 程式完全不用改（D10）。

### D2. 讀取最近一場活動的有效結果（`results/reader.py`）

```python
@dataclass(frozen=True)
class SubmissionResult:        # 不含送出者（CSV 不含學生個資）
    group_number: int
    rank: int
    elapsed: str               # elapsed_text(opened_at, received_at)，例如 "3.2"
    answers: dict[int, str]    # part_index → 答案

@dataclass(frozen=True)
class QuestionOutcome:
    question_id: int
    position: int
    question_key: str
    label: str                 # 題號（CSV 的「題號」欄）
    title: str                 # 「第 N 題」
    kind: str                  # SINGLE | GROUP
    status: str                # CLOSED | ANSWERING | NOT_OPENED
    round_number: int | None   # 有效輪次編號（CLOSED 才有）
    parts: list[PartInfo]      # part_index、part_label、answer_cell（匯入當下位置）
    participants: list[int]    # 有效輪次的參與組號（CLOSED 才有）
    submissions: list[SubmissionResult]  # 依 rank（CLOSED 才有）

    @property
    def winner(self) -> SubmissionResult | None: ...  # rank 1

def latest_activity() -> Activity | None          # 沿用 activities.services.latest_activity
def outcomes(activity) -> list[QuestionOutcome]   # 依 position
```

- 狀態以 `ActivityQuestion.status` 為準：`CLOSED` 時讀 `valid_closed_round()`（已結束且未作廢）的參與組別與送出；`ANSWERING`、`NOT_OPENED` 一律不讀任何輪次（含已作廢的舊輪次），符合 SpecKit FR-002、FR-019。`activity-extras` 的重新開放會把舊輪次作廢、題目改回作答中，因此不需要配合修改。
- 查詢以 `prefetch_related` 一次取得題目、小題、輪次、參與組別、送出與小題答案，不逐題查詢（SC-009：200 題 × 10 小題 × 10 組在 10 秒內）。不讀取 `Submission.student`。
- 送出的組別若不在參與組別中（理論上不會發生，組別在作答中鎖定），CSV 仍照順位列出，不遺漏任何送出。

### D3. 寫回預覽（`results/writeback.py` 的 `preview(teacher)`）

依序：

1. `latest_activity()` 為空 → `NO_ACTIVITY_RESULTS`（404）。
2. `outcomes(activity)`；沒有任何 `winner` → `NOTHING_TO_WRITE`（409），**不連線 Google**。
3. 未設定 Google 串接 → `GOOGLE_NOT_CONFIGURED`；未連結 → `GOOGLE_NOT_CONNECTED`（D7 的寫回訊息）。
4. `SheetsService.read_sheet(teacher, activity.spreadsheet_id, activity.sheet_id)`：取得目前的試算表名稱、分頁名稱（改名後仍以分頁 ID 找到）、`GridSnapshot`、本系統 metadata 與受保護範圍（D6）。錯誤依 D7 改寫。
5. 對每個有 `winner` 的題目、每個小題建立一個項目（`key = "<question_key>:<part_index>"`），以 `codec.locate(sheet.metadata, slots)` 一次定位：

| locate 結果 | 項目狀態 | 位置與目前內容 |
|---|---|---|
| `FOUND` | `EMPTY`／`OVERWRITE`／`SAME_CONTENT` | 位置＝標註所在格，再依目前的合併範圍正規化為左上角；目前內容＝該格的 `formattedValue`（不在 `cells` 中視為空白） |
| `NOT_FOUND` | `ANNOTATION_MISSING` | 後備位置＝`ActivityQuestionPart.answer_cell`，同樣正規化為左上角；目前內容＝後備位置的內容 |
| `DUPLICATED` | `ANNOTATION_DUPLICATED` | 沒有位置，一律略過 |

   - `EMPTY`／`OVERWRITE`／`SAME_CONTENT`：目前內容 `strip()` 後為空 → `EMPTY`；與答案 `strip()` 後相同 → `SAME_CONTENT`；其餘 → `OVERWRITE`（SpecKit research R5）。
   - `hidden`：位置（或後備位置）的列在 `hidden_rows` 或欄在 `hidden_columns`。
   - **後備位置不可勾選**（使用者決定）：後備位置是本系統任何標註所在的格子（`codec.annotated_cells(metadata)`，見 D6），或與另一個 `ANNOTATION_MISSING` 項目的後備位置相同時，`fallback_blocked` 記下原因文字，例如「匯入時位置 G9 目前是第 4 題的作答格，無法寫入」「匯入時位置 G9 目前是第 3 題（1）的題目格，無法寫入」「匯入時位置 G9 與第 5 題的匯入時位置相同，無法寫入」。題號取自試算表上 `qimport.set` 的題號（`n`），找不到時寫「其他題目」；角色為題目格（`Q`）、作答格（`A`）、共同題幹（`S`）。
6. 項目全部是 `ANNOTATION_MISSING`（含不可勾選）→ `NOT_THIS_SHEET`（409），附試算表名稱、分頁名稱與連結（SpecKit US5-4）。
7. 不寫入的題目：`NOT_OPENED` →「未開放，不寫入」、`ANSWERING` →「作答中，結束後才可寫回」、`CLOSED` 無 `winner` →「無組別送出，不寫入」。
8. 摘要：`EMPTY`、`OVERWRITE`、`SAME_CONTENT` 的數量，以及 `ANNOTATION_MISSING`＋`ANNOTATION_DUPLICATED` 的數量（「U 格無法定位」）。
9. 存入預覽（D4），回傳預覽片段（D11）。

- 定位用 `read_sheet` 已取得的 metadata 呼叫 `codec.locate`，不另外呼叫 `locate_answer_cells`（後者會再讀一次 Google）。一次預覽共 4 次 Google 讀取（試算表資訊、使用範圍、metadata、格子）。
- 與 SpecKit 的差異（老師看到的行為相同或更嚴格）：SpecKit 只在「兩個角色落在同一格」時判為標註重複；本專案沿用 change 2 的 `locate`，同一作答格的標註出現在兩格以上也判為重複，與 005 FR-010 的文字一致。

### D4. 預覽保存在記憶體、冪等與並行

- `PreviewStore`：模組層級的 `dict[preview_id, Preview]`＋`threading.Lock`。`preview_id` 為 `secrets.token_urlsafe(9)`（12 個字元）。每位老師只保留最新一份（新預覽取代舊的；寫入中的那份保留到完成）；建立 15 分鐘後失效，以 `activities.clock.now()` 判斷（測試可控制時間）。每次存取時順便清除過期的預覽。
- `Preview` 保存：老師、活動 ID、寫回目標、目前名稱、建立時間、結果指紋（D5）、項目、不寫入的題目、摘要、`state`（`READY` → `WRITING` → `DONE`）、`DONE` 時的寫回結果。
- **確認的臨界區**：在鎖內完成「找預覽（不存在、不是這位老師或已過期 → `PREVIEW_EXPIRED`）→ `DONE` 就回傳同一份結果 → `WRITING` 或另一個寫回進行中（全域旗標）→ `IN_PROGRESS` → 驗證輸入（D5）→ 設為 `WRITING` 並設定全域旗標」，之後才放開鎖去呼叫 Google；`finally` 在鎖內清除旗標。`runserver` 以多執行緒在同一個行程處理請求，所以這個鎖能讓連點與多裝置同時確認只寫一次（SpecKit research R8 的「同步臨界區」）。
- *替代方案*：存在資料庫（如 change 2 的 `ImportDraft` 以條件式更新搶確認權）—— 預覽內含答案與試算表內容，存進資料庫還要另外清除；預覽本來就是短期狀態，伺服器重新啟動後請老師重新預覽是安全的（確認前一定重新比對），因此與 SpecKit 相同只放記憶體。

### D5. 確認寫回（`confirm(teacher, preview_id, mode, fallback_keys)`）

1. **臨界區與輸入驗證**（D4）：
   - `mode`：空白、`OVERWRITE_ALL` 或 `SKIP_NON_EMPTY`，其他 → 400「覆蓋選項不正確」／「請選擇「全部覆蓋」或「略過已有內容的格子」」。
   - `fallback`（可重複的表單欄位）：最多 2,000 個、不重複、每個都必須是本預覽中 `ANNOTATION_MISSING` 且可勾選的項目，否則 400「勾選的「寫入匯入時的位置」不正確」／「請重新預覽後再勾選」。
   - 有 `OVERWRITE` 項目，或勾選的後備位置目前有不同內容，而 `mode` 空白 → `OVERWRITE_REQUIRED`（400）。
2. **重新比對**：再呼叫一次 `read_sheet` 與 `outcomes`，以 D3 同一個函式重新產生項目。
   - 結果指紋：每題 `(question_id, status, 有效輪次編號, 搶答成功組號)` 排序後的 SHA-256。不同 → `STALE`「搶答結果在預覽後有變動（第 3 題），請重新預覽」，列出元組有變動的題目（SpecKit 在這種情況可能列不出題號，這裡一定列出）。
   - 項目比對：每個 `key` 的狀態、位置、目前內容、後備位置與是否可勾選。不同 → `STALE`「學習單在預覽後有變動（第 3 題作答格），請重新預覽」。
   - `STALE` 時刪除這份預覽（只能重新預覽）。
3. **寫入計畫**（SpecKit data-model §3.3，加上不可勾選的規則）：

| 狀態 | `SKIP_NON_EMPTY` | `OVERWRITE_ALL` |
|---|---|---|
| `EMPTY` | 寫入 | 寫入 |
| `OVERWRITE` | 略過（已有內容） | 寫入（計入覆蓋） |
| `SAME_CONTENT` | 不寫，不計入略過 | 不寫 |
| `ANNOTATION_MISSING` 已勾選 | 依後備位置的內容套用上面三列 | 同左 |
| `ANNOTATION_MISSING` 未勾選或不可勾選 | 略過（找不到標註） | 略過（找不到標註） |
| `ANNOTATION_DUPLICATED` | 略過（標註重複） | 略過（標註重複） |

   寫入值為答案原文（不 `strip`、不加組名）。
4. **受保護範圍先檢查**（D6）：計畫中有任何格子落在受保護範圍 → `SHEET_PROTECTED_RANGE`「第 3、5 題作答格位於受保護範圍，無法寫入」，不呼叫寫入。
5. **寫入**：計畫不是空的才呼叫 `SheetsService.write_cells(teacher, spreadsheet_id, sheet_id, updates)`（單一 `values:batchUpdate`、`RAW`）；全部都是「已是相同內容」或略過時不呼叫 Google，結果為「已寫回 0 格（0 題）」加上略過原因。
6. **結果**：寫入格數、寫入題數（不重複的題目數）、覆蓋格數、略過格數與原因（依「已有內容、找不到標註、標註重複」順序，只列大於 0 的）、試算表連結（`Activity.source_url`）。預覽改為 `DONE` 並快取結果，寫入成功紀錄（D9）。
7. **失敗**：`STALE` 以外的錯誤讓預覽回到 `READY`（老師可直接重試），寫入失敗紀錄與錯誤代碼。

### D6. 受保護範圍與標註格（`google_sheets` 的附加修改）

- `gateway.GRID_FIELDS` 加上 `protectedRanges(range,unprotectedRanges,warningOnly,requestingUserCanEdit)`；`get_grid` 只保留 `warningOnly` 不為真、且 `requestingUserCanEdit` 不為真的保護，轉成 `ProtectedArea(start_row, start_col, end_row | None, end_col | None, except_areas)`（Google 的 `GridRange` 為 0 起算、結尾不含、缺少表示到分頁邊界；轉成 1 起算、含頭尾）。`GridSnapshot` 新增 `protected_areas`（預設空清單）與 `is_protected(ref)`。題目匯入不使用這個欄位，行為不變。
- 先檢查而不是等 Google 拒絕：Google 拒絕寫入受保護格子時的錯誤不會指出是哪一格（SpecKit `c039c4b` 也因此改為讀取受保護範圍來比對），而且官方文件沒有明訂這種拒絕的 HTTP 狀態碼，無法可靠地與其他錯誤區分；寫入前比對就能確定地指出題號，且完全不呼叫寫入。萬一在重新讀取與寫入之間（通常不到 1 秒）才加上保護，Google 的拒絕依 change 2 既有的對應顯示（403 為「沒有編輯權限」，其他為「暫時無法連線」），試算表同樣不變。
- `codec.annotated_cells(entries) -> dict[str, list[tuple[question_key, part_index, role]]]`：以 `_placements` 列出本系統每個標註所在的格子；`codec.set_labels(entries) -> dict[question_key, label]`：從 `qimport.set` 取題號。兩者給 D3 的「不可勾選」使用。
- `FakeGoogle` 新增：`protect(spreadsheet_id, sheet_id, area, *, exceptions=(), warning_only=False, can_edit=False)`，`get_grid` 回傳受保護範圍；`update_values` 寫到老師不能編輯的受保護格子時以 403 拒絕且不寫入任何格子（模擬上述的競爭情況）；另記錄每次 `update_values` 的呼叫，讓測試檢查「只寫一次」「沒有呼叫寫入」。

### D7. 寫回情境的錯誤訊息（`results/errors.py`）

`WritebackError(UserErrorException)` 帶 `code`、訊息、修正方式，以及畫面要提供的動作（`google_link`：「前往連結 Google 帳號」、`sheet_link`：試算表連結、`retry_preview`：「重新預覽」、`keep_preview`：錯誤顯示在預覽上方、預覽保留可重試）。

| code | HTTP | 訊息／修正方式 | 動作 |
|---|---|---|---|
| `NO_ACTIVITY_RESULTS` | 404 | 尚無搶答活動結果可寫回或匯出／請先開始活動並完成至少一題 | |
| `NOTHING_TO_WRITE` | 409 | 本場活動沒有搶答成功的答案可寫回／可先匯出 CSV 保存結果 | |
| `NOT_THIS_SHEET` | 409 | 這份學習單上找不到本場活動的作答格標註／請確認是否為本場活動使用的學習單：<試算表>／<分頁> | 試算表連結 |
| `PREVIEW_EXPIRED` | 410 | 預覽已失效／請重新預覽 | 重新預覽 |
| `STALE` | 409 | 學習單（或搶答結果）在預覽後有變動（…），請重新預覽／請重新預覽 | 重新預覽 |
| `IN_PROGRESS` | 409 | 寫回進行中，請稍候／完成後會顯示寫回結果 | 保留預覽 |
| `OVERWRITE_REQUIRED` | 400 | 有作答格已有內容，請選擇「全部覆蓋」或「略過已有內容的格子」／選擇覆蓋選項後再按「確認寫回」 | 保留預覽 |
| `INVALID_INPUT` | 400 | D5 的兩種輸入錯誤 | 保留預覽 |
| `SHEET_PROTECTED_RANGE` | 403 | D5 步驟 4 的訊息／請擁有者解除保護或將你加入可編輯名單；試算表未被修改 | 保留預覽 |

`SheetsError` 依 `code` 改寫成寫回的文字（`answer-writeback`「寫回時的 Google 錯誤」）：`GOOGLE_NOT_CONNECTED`、`GOOGLE_AUTH_EXPIRED`（加「前往連結 Google 帳號」）、`SHEET_NOT_FOUND`、`SHEET_TAB_NOT_FOUND`、`SHEET_NO_EDIT_PERMISSION`、`GOOGLE_UNAVAILABLE`、`GOOGLE_RATE_LIMITED`；在確認階段發生的都「保留預覽」。其餘（`GOOGLE_NOT_CONFIGURED`、`SHEET_FORBIDDEN`、`SHEET_EMPTY`、`SHEET_TOO_LARGE`、`SHEET_NOT_NATIVE`）沿用 change 2 的文字。所有訊息都是固定文字，不含 Google 的錯誤原文、權杖或內部細節。

### D8. CSV（`results/csv_export.py`）

- 資料列依 `result-export` spec：`CLOSED` 題目先依順位列出已送出的組別、再依組號列出未送出的參與組別，每組依小題順序各一列；`ANSWERING`、`NOT_OPENED` 各一列只有題號與狀態。送出時間沿用 `elapsed_text()`（與監控看板相同的四捨五入）。
- 自行編碼（不使用 `csv` 模組，規則才能完全對應 SpecKit `contracts/csv-format.md`）：

```python
def neutralize(value: str) -> str:      # 只處理 = 與 @（SpecKit Clarifications Q3）
    return "'" + value if value[:1] in ("=", "@") else value

def escape(value: str) -> str:          # 含 , " CR LF 才加引號
    if any(ch in value for ch in ',"\r\n'):
        return '"' + value.replace('"', '""') + '"'
    return value

def encode(rows) -> bytes:              # BOM + 每列以 CRLF 結尾
    text = "".join(",".join(escape(neutralize(v)) for v in row) + "\r\n" for row in rows)
    return ("﻿" + text).encode("utf-8")
```

- 回應：`HttpResponse(content_type="text/csv; charset=utf-8")`，`Content-Disposition: attachment; filename="activity-results.csv"; filename*=UTF-8''<percent-encoded 搶答結果_YYYYMMDD-HHmm.csv>`；時間為 `timezone.localtime(activity.started_at)`（`TIME_ZONE = "Asia/Taipei"`）。回應前寫入匯出紀錄。

### D9. 寫回與匯出紀錄（`ExportEvent`，`export_events`）

| 欄位 | 說明 |
|---|---|
| `at`、`actor`（FK User，PROTECT）、`activity`（FK Activity，CASCADE） | |
| `type` | `WRITEBACK_SUCCEEDED`／`WRITEBACK_FAILED`／`CSV_EXPORTED` |
| `spreadsheet_id` | 寫回才有 |
| `written`、`overwritten`、`skipped`、`rows` | 計數（≥ 0，預設 0） |
| `failure_code` | `WRITEBACK_FAILED` 才有（D7 或 `SheetsError` 的 code） |

不存答案、試算表內容、權杖。`results` 的 logger 只記錄代碼與計數。沒有畫面，以測試與資料庫檢查驗證（與 change 2 的 `QuestionEvent`、change 3 的 `ActivityEvent` 相同）。

### D10. 對共用檔案的修改（與 `activity-extras` 平行）

只做下列附加修改，不改 `activities/*.py`、不在 `activities` 新增 migration：

| 檔案 | 修改 |
|---|---|
| `buzzer/settings.py` | `INSTALLED_APPS` 加入 `results` |
| `buzzer/urls.py` | 加一行 `include("results.urls")` |
| `templates/activities/_teacher_region.html` | 兩個分支的最上方各 include 一次 `results/_toolbar.html` |
| `templates/activities/_summary.html` | 結尾 include `results/_save_panel.html` |
| `templates/activities/teacher.html` | 加入寫回對話框 `<dialog>` 與 `result-export.js` |
| `static/css/app.css` | 檔尾新增寫回對話框、項目卡片與工具列的樣式 |
| `google_sheets/{gateway,grid,codec,testing}.py` | D6 的附加欄位與函式 |
| `core/tests/test_secrets.py` | 新增一個測試類別 |
| `README.md` | 「目前完成」加一行、檔尾新增本 change 的人工驗證清單 |

若 `activity-extras` 先合併，開 PR 前把 `main` 合併進本 branch，解決樣板與 README 的衝突，確認 `results` 的 migration 仍只依賴 `activities` 的既有 migration，再跑一次全部測試。

### D11. 端點與畫面

| 路徑 | 方法 | 回應 |
|---|---|---|
| `/teacher/activity/writeback/preview/` | POST | JSON `{html}`（預覽片段）；錯誤為 `{error, html, keep_preview}` |
| `/teacher/activity/writeback/confirm/` | POST（`preview`、`mode`、`fallback`×n） | JSON `{html}`（結果片段）；錯誤同上 |
| `/teacher/activity/export.csv` | GET | CSV 檔；錯誤為 JSON `{error}` |

- 三者都用 `poll_endpoint(TEACHER, poll=False)`：學生得到 JSON 403「此功能僅限老師使用」、未登入得到 JSON 401（含登入頁網址），回應不含任何結果資料；預覽與確認另加 `require_POST`（CSRF 以頁面上的權杖放在 `X-CSRFToken`，與 change 3 相同）。預覽會建立狀態，所以用 POST（SpecKit 相同）。
- **入口**：`_toolbar.html`（`aria-label="寫回與匯出"`）放在輪詢區塊內，因此開始第一場活動後會自動啟用；有活動的判斷只用既有的 view 資料（`view.state != "IDLE" or view.summary`），不需修改 `activities` 的 view model。從未有活動時兩個按鈕 `disabled` 並顯示「尚無搶答活動結果可寫回或匯出」。活動結束摘要下方的「保存本場結果」區塊放同樣兩個按鈕。按鈕以 `data-writeback-open`、`data-export-csv` 標記，JavaScript 以事件委派處理，區塊被輪詢替換後仍有效。
- **寫回對話框**：`teacher.html` 中、輪詢區塊之外的 `<dialog data-writeback-dialog>`（不會被輪詢替換）。手機（未滿 640px）全螢幕、桌機置中最大寬 960px，內容區垂直捲動。內容依序：載入中「正在讀取學習單…」→ 預覽片段（目標連結、摘要、錯誤區、項目卡片、不寫入的題目、覆蓋選項 `fieldset`、「取消」「確認寫回」）→ 結果片段（結果文字、「開啟試算表」新分頁、「關閉」）或錯誤片段（訊息＋修正方式＋動作）。
- **`result-export.js`**：
  - 開啟對話框立即 POST 預覽；「確認寫回」在有覆蓋選項而未選擇時 `disabled`；送出時帶 `mode` 與勾選的 `fallback`，按鈕顯示「寫回中…」並停用所有輸入，對話框的 `cancel` 事件（Esc）在寫入期間被取消；「重新預覽」重新 POST 預覽。
  - 「匯出結果 CSV」：`fetch` GET，回應是 `text/csv` 時轉成 Blob，以暫時的 `<a download>` 觸發下載（檔名取自 `Content-Disposition` 的 `filename*`），之後 `revokeObjectURL`；否則顯示 JSON 的訊息與修正方式（`role="alert"`），401 時導向登入頁。下載期間按鈕顯示「匯出中…」並停用。
- **純文字**：答案、組名、目前內容、試算表名稱都經 Django 樣板自動跳脫，以 `white-space: pre-wrap; overflow-wrap: anywhere` 保留換行並折行，不用 `|safe`；JavaScript 只把伺服器產生的片段放進對話框，不自行組字串。
- **樣式**：沿用 `tokens.css` 與既有按鈕；「確認寫回」為強調色（珊瑚橘），「寫回 Google 試算表」「匯出結果 CSV」為主要按鈕；`OVERWRITE` 項目卡片外框用 `--color-accent`；觸控區 ≥ 44px。

### D12. 測試策略（不連網、不用真實憑證）

- 沿用 change 2 的 `FakeGoogle` 與 `GOOGLE_ALLOW_NETWORK = False` 安全閥（漏掉 mock 的呼叫會直接失敗）；活動資料以測試輔助函式直接建立（題目、輪次、參與組別、送出、作廢輪次），時間以 `activities.clock.now()` 控制。
- **單元測試**：CSV 編碼的表格式測試（BOM、CRLF、逗號／雙引號／CR／LF、`=`／`@` 加前綴、`+`／`-`／Tab／CR 不加、先防注入再跳脫、中文、500 字）；`reader`（作廢輪次、作答中與未開放不帶送出、未送出組別、不含送出者）；受保護範圍的轉換（例外範圍、到邊界、只顯示警告、可編輯）；`annotated_cells`、`set_labels`。
- **寫回服務**（以 `FakeGoogle`）：五種項目狀態、隱藏、合併格、插入列後的新位置、刪除列後找不到、勾選後備位置、不可勾選的三種原因、標註重複、`NOT_THIS_SHEET`、`NOTHING_TO_WRITE` 不呼叫 Google、兩種覆蓋選項、`OVERWRITE_REQUIRED`、不合法的 `mode`／`fallback`、`STALE`（作答格內容變動、題目在預覽後結束）、`PREVIEW_EXPIRED`（15 分鐘、被新預覽取代）、冪等（`DONE` 回傳同一結果、`WRITING` 回 `IN_PROGRESS`、多執行緒同時確認只呼叫一次寫入）、Google 錯誤（未連結、授權失效、404、分頁被刪除、403、受保護範圍、逾時、429）都不改變任何格子並留下失敗紀錄、純文字寫入、只有被寫入的格子改變、標註不變。
- **端點與畫面**（Django test client）：每個 spec scenario 至少一個測試；學生與未登入請求三個端點的回應與「不含結果資料」；預覽片段的文字與 HTML 跳脫；入口在各階段的狀態；CSV 的標頭、檔名、內容與列數公式（SC-007）。
- **效能**（SC-009）：10 組 × 200 題 × 10 小題的合成資料，CSV 匯出與寫回預覽（`FakeGoogle`）各在 10 秒內完成，且確認寫回只呼叫一次 `update_values`。
- **機敏資料**：擴充 `core/tests/test_secrets.py`：寫回與匯出的回應、紀錄（含 `ExportEvent`）不含 Google 用戶端密鑰、加密金鑰、權杖、測試密碼與答案文字。
- **人工驗證**：真實 Google 的寫回（插入列、覆蓋、略過、預覽後修改、受保護範圍、檢視者權限）、對話框互動、Excel 與 Google 試算表開啟 CSV、375px／1440px 版面，寫成 README 清單。

## Risks / Trade-offs

- [預覽只在記憶體：伺服器重新啟動後失效、多行程部署不適用] → 老師重新預覽即可（確認前一定重新比對，不會寫錯）；本專案只以 `runserver` 單一行程執行（D1 Non-Goals）。
- [`values:batchUpdate` 的全有或全無依賴 Google] → 單一請求、Google 驗證失敗時整批拒絕（SpecKit research R6 相同依據）；網路在 Google 套用後才中斷時系統回報暫時無法連線，老師重試時預覽會顯示「已是相同內容」，不會重複寫入。
- [重新比對與寫入之間（通常不到 1 秒）有人修改試算表或加上保護] → 與 SpecKit 相同接受；加上保護的情況 Google 會拒絕，試算表不變。
- [只要任何一題的狀態在預覽後改變（例如開放了下一題）就必須重新預覽] → 與 SpecKit 相同，寧可要求重新預覽也不寫入老師沒看過的結果；對話框開啟期間老師通常不會操作活動。
- [匯入時位置超出目前分頁的範圍（大量刪除列後）時寫入會被 Google 拒絕，顯示「暫時無法連線」] → 極少發生（分頁預設 1,000 列，作答格上限 500 列）；README 註明。
- [「已有內容」以顯示值判斷：作答格內是結果為空字串的公式時會被視為空白並直接寫入] → 與 SpecKit 相同的定義；README 提醒作答格不要放公式。
- [每次預覽與確認各讀取 Google 4 次] → 遠低於 Sheets API 的每分鐘讀取上限；超過時顯示「Google 使用量暫時超過上限」。
- [寫回對話框、下載與版面沒有自動化測試] → 伺服器端規則與片段內容以 Django 測試涵蓋；互動逐條列入 README 人工驗證清單。

## Migration Plan

1. `python manage.py migrate` 新增 `export_events`（`results` 的第一個 migration，只依賴 `activities` 與 `accounts` 既有的 migration）；既有資料表與資料不變。
2. 不新增環境變數與套件；寫回沿用既有的 Google 設定與老師的 Google 帳號連結，未設定時寫回顯示「系統尚未設定 Google 試算表串接」，匯出照常可用。
3. 回滾：移除 `results` app、三處樣板 include 與 `google_sheets` 的附加欄位，刪除 `export_events` 資料表；不影響其他資料。

## Open Questions

（無。後備位置不可勾選的規則已由使用者決定，需由使用者告知 SpecKit 組。）
