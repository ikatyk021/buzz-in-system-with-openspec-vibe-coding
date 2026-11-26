# Design：搶答活動核心

## Context

- 動機與範圍見 `proposal.md`；行為規格見 `specs/`（新增 `activity-control`、`activity-monitor`、`student-buzzer`、`answer-countdown`、`live-sync`；修改 `teacher-navigation`、`group-management`、`user-auth`）。
- 專案層級決定沿用 `foundation-auth-groups` design D1：Django 5.2、SQLite（`transaction_mode = "IMMEDIATE"`、`timeout = 20`）、伺服器端樣板、只在本機以 `runserver` 執行、即時同步採每 0.5 秒輪詢。
- 既有程式可直接沿用：`core/errors.py`（`UserError`、`UserErrorException`）、`core/permissions.py`（`teacher_required`、`student_required`）、`core/context_processors.py` 的 `TEACHER_NAV`、`templates/teacher_base.html`、`static/js/confirm.js`、`static/css/tokens.css`（已含 007 的 `--connection-banner-h`、`--answering-head-h`）與 `app.css`（`html`、`body` 已是 `overflow-x: clip`）。組別是 `accounts.User.group_number`（1–N 或空）與 `teams.GroupSettings.group_count`。
- 題目集由 `sheets-question-import`（change 2，app `questions`）提供，已合併進 `main`。D2 的對照表與 D11 的鎖定呼叫點已以合併後的程式確認（tasks 1.2）：模型與欄位名稱和 change 2 design D13 相同；`question_set_lock_error()` 只在三個服務的開頭呼叫，交易內的第二次檢查由本 change 補上（D11）。
- 對齊來源：SpecKit `main` 分支 commit `a47c8dd` 的 002、004、007 規格與前端畫面文字；寫回目標欄位取自 005 `data-model.md` §1.1–1.2。實作前再次比對，SpecKit `main` 與 `a47c8dd` 相同（tasks 1.3）。

## Goals / Non-Goals

**Goals：**

- 以 Django 內建的交易與唯一限制保證 SpecKit 要求的並行規則：同一時間一場活動、每組每題一筆、順位不重複、每題只結束一次。
- 輪詢不拖慢搶答：輪詢請求只讀資料庫、不寫 session，送出與老師操作才寫入。
- 資料模型一次到位（輪次、作廢、寫回目標、作答格位置、參與組別），讓 change 4、5 只需新增功能，不需改資料表結構。
- 不新增任何套件。

**Non-Goals：**

- 伺服器重新啟動時捨棄作答中題目的送出（SpecKit 002 FR-020a、004 FR-026）、重新開放、各組在線人數：在 `activity-extras` 實作。本 change 的所有資料都已寫入資料庫，伺服器重新啟動後活動照常依結束時間點繼續（見 Risks）。
- 瀏覽器自動化測試：本專案沒有這類工具，畫面互動（輪詢、倒數、固定列、對話框）列入 README 人工驗證清單。
- 投影模式、歷史活動瀏覽（SpecKit 皆未列入）。

## Decisions

### D1. 新 app `activities` 與分工

```text
activities/
  models.py          # D2 的資料表
  clock.py           # now()：測試可替換的時間來源
  countdown.py       # 倒數規則的 Python 版本（D12）
  services.py        # 開始活動、開放、結束、回到等待、結束活動、到期結算、送出、鎖定檢查
  views_model.py     # 組出老師畫面與學生畫面的資料（student_view、teacher_view）
  views.py           # 頁面、輪詢端點、操作端點
  urls.py
templates/activities/        # 老師頁、學生頁與各區塊片段（與其他 app 相同放在 repo 根目錄的 templates/）
static/js/live-sync.js       # 輪詢、片段替換、斷線提示、倒數（兩頁共用）
static/js/student-buzzer.js  # 字數計數、送出
static/js/teacher-activity.js# 老師操作、確認視窗、結果對話框
```

- `/teacher/` 的 view 由 `core` 移到 `activities`，URL 名稱 `teacher_activity` 不變，因此 `TEACHER_NAV` 與登入後導向都不用改。
- 依賴方向：`activities` → `accounts`、`questions`（讀取題目集）；`teams` 只呼叫 `activities.services` 的組別鎖定檢查，`questions/locks.py` 只在函式內查詢 `activities` 的模型（D11），兩者都不在模組層級 import `activities`，避免循環。
- 組名一律顯示為「第 n 組」，由單一函式產生。

### D2. 資料模型

| 模型 | 主要欄位 | 限制 |
|---|---|---|
| `Activity` | `phase`（`WAITING`／`ANSWERING`／`CLOSED`／`ENDED`）、`current_question`（可空）、`started_at`、`started_by`、`ended_at`、寫回目標 `spreadsheet_id`、`spreadsheet_title`、`sheet_id`、`sheet_title`、`source_url`、`is_open`（未結束為 True，結束後為 NULL） | `is_open` 唯一：同一時間至多一場未結束 |
| `ActivityQuestion` | `activity`、`position`、`question_key`、`label`、`kind`（`SINGLE`／`GROUP`）、`stem_text`（可空）、`status`（`NOT_OPENED`／`ANSWERING`／`CLOSED`）、`current_round`（0＝未開放過） | `(activity, position)` 唯一 |
| `ActivityQuestionPart` | `question`、`part_index`（0 起）、`part_label`（單題為空，題組為「（1）」…）、`question_text`、`answer_cell`（匯入當下的 A1 位置） | `(question, part_index)` 唯一 |
| `QuestionRound` | `question`、`number`（1 起）、`seconds`、`opened_at`、`ends_at`、`opened_by`、`closed_at`（可空）、`closed_reason`（`TIME_UP`／`MANUAL`／`ACTIVITY_ENDED`）、`voided`（預設 False） | `(question, number)` 唯一；每題至多一個「已結束且未作廢」的輪次（部分唯一限制） |
| `RoundParticipant` | `round`、`group_number`、`member_count` | `(round, group_number)` 唯一 |
| `Submission` | `round`、`group_number`、`student`、`received_at`、`rank` | `(round, group_number)` 唯一、`(round, rank)` 唯一 |
| `SubmissionPart` | `submission`、`part_index`、`answer` | `(submission, part_index)` 唯一 |
| `ActivityEvent` | `activity`、`at`、`actor`（可空）、`type`（`STARTED`／`QUESTION_OPENED`／`QUESTION_CLOSED`／`BACK_TO_WAITING`／`ENDED`）、`question`（可空）、`detail`（秒數或結束原因） | 不存答案內容 |

- **輪次與作廢放在 `QuestionRound`**：SpecKit 在 `submissions` 與 `question_results` 兩張表各放一份 `round`／`voided`，但兩者永遠一起作廢；放在輪次上只有一份，不會不一致。開放時間、結束時間點、秒數、結束原因都是「每一輪」的屬性，也放在這裡；`Activity` 只記目前是哪一題。
- **題目結果不另存一份答案**：已結束、未作廢輪次中 `rank = 1` 的送出就是搶答成功組與其各小題答案；`closed_at`、`closed_reason` 在結束時寫入輪次。這同時滿足 `activity-control`「題目結果」的所有欄位，又避免結果表與送出表內容不一致。
- **作答格位置存在 `ActivityQuestionPart.answer_cell`、寫回目標存在 `Activity`**：與 SpecKit 005 §1.1–1.2 相同，change 4 直接讀取。`question_key`＋`part_index` 用來回查試算表上的標註。
- **送出存組別編號而非外鍵**：組別在本專案只是 `User.group_number`，沒有組別資料表；送出時記下當下的編號，之後學生改組不影響紀錄。

**題目集對照（change 2 design D13；tasks 1.2 已以合併後的 `questions/models.py` 確認）**：

| 本 change 複製到 | 來源（app `questions`） |
|---|---|
| `Activity.spreadsheet_id`、`spreadsheet_title`、`sheet_id`、`sheet_title`、`source_url` | `QuestionSet` 同名欄位（單例，以 `QuestionSet.objects.first()` 取得） |
| `ActivityQuestion.position`、`question_key`、`label`、`kind`、`stem_text` | `QuestionSetQuestion` 同名欄位（`question_set.questions.order_by("position")`） |
| `ActivityQuestionPart.part_index`、`part_label`、`question_text`、`answer_cell` | `AnswerSlot` 同名欄位（`question.slots.order_by("part_index")`） |

*替代方案*：活動直接引用題目集的題目 —— change 2 重新匯入會整份取代題目集，舊活動會斷鏈，且違反「之後的變動不影響本場」，不採用（與 SpecKit 004 R3 相同）。

### D3. 開始活動

`start_activity(teacher)` 在一個 `transaction.atomic()`（IMMEDIATE，一開始就取得寫入鎖）內：

1. 確認沒有 `is_open` 的活動，否則拒絕「已有進行中的搶答活動」。
2. 讀取目前題目集；沒有或 0 題 → 「尚未匯入題目」「請先到題目管理匯入學習單」。
3. 確認至少一個組別有成員（`group_number` 在 1–N 的學生）；否則「尚無任何組別有學生」「請先到組別管理分組」。
4. 建立 `Activity`（含寫回目標）、逐題建立 `ActivityQuestion` 與 `ActivityQuestionPart`，寫入 `STARTED` 事件。

任一步驟丟出例外時整個交易回滾，不會留下一半的活動。

### D4. 狀態轉換與冪等

| 操作 | 允許的階段 | 已達目標時（視為成功、不改資料） | 其他情況的拒絕訊息 |
|---|---|---|---|
| 開放 `open(q, seconds)` | 等待開放、已結束（q 為未開放） | q 已是作答中的題目 | 作答中其他題：「目前第 X 題作答中，請先結束搶答再開放其他題目」；q 已結束：「此題已結束，不能再次開放」「請選擇其他題目」；秒數：「作答秒數須為 5～600 的整數」「例如 60」 |
| 結束搶答 `close(q)` | 作答中且目前題目為 q | q 已結束（含時間到或另一個裝置的結束活動先發生） | q 不是目前題目也未結束：說明目前階段 |
| 回到等待 `back_to_waiting()` | 已結束 | 已在等待開放 | 說明目前階段 |
| 結束活動 `end()` | 等待開放、作答中、已結束 | 活動已結束 | 沒有活動：「目前沒有進行中的活動」 |

- 所有操作都在 IMMEDIATE 交易內先「到期結算」（D5）、再讀取最新狀態並檢查，因此兩個裝置同時操作時，後到的一方看到的是先到者完成後的狀態，自然落入「已達目標」或「拒絕」。
- 結束搶答帶題目參數：舊分頁對已換題的活動按「結束搶答」時，不會誤結束新題目。
- 開放題目時：`current_round + 1`、建立 `QuestionRound`（`opened_at = now`、`ends_at = now + seconds`）、記錄 `RoundParticipant`（當下 `group_number` 在 1–N 且人數 ≥ 1 的組別）、活動進入作答中、寫入 `QUESTION_OPENED` 事件。
- 秒數只接受 `^\d+$` 且 5 ≤ s ≤ 600；空白、小數、全形或中文數字都拒絕；欄位未送出時視為 60。
- 預選下一題：目前題目之後第一個未開放的題目，找不到則從頭找，再找不到則顯示「本場題目已全部完成，可結束活動」（與 SpecKit 004 R4 相同）。老師可在清單點選其他未開放題目，以 `/teacher/?q=<題目>` 指定開放表單的題目。

### D5. 時間到：到期即結算（不使用背景排程）

- 結算函式 `close_if_due()`：若活動在作答中且 `now ≥ ends_at`，就在交易中以原因 `TIME_UP` 結束該題，`closed_at` 設為 `ends_at`（不是處理當下的時間）。函式先不開交易做一次快速讀取，只有真的到期時才開 IMMEDIATE 交易並重新檢查，所以重複呼叫是安全的。
- 呼叫點：學生與老師的頁面、輪詢、送出、所有老師操作，以及組別鎖定檢查（D11，避免已到期但尚未結算時誤判為作答中）。
- 送出一律以 `received_at < ends_at` 判斷，結束時間點當下或之後抵達的送出被拒絕。
- 效果：只要有任何畫面開著（每 0.5 秒輪詢），到期後 0.5 秒內就會結算；完全沒有人在線時，下一次有人開啟任何相關畫面就會先結算，結束時間仍是結束時間點，送出紀錄不受影響，因此與「伺服器在結束時間點自動結束」的結果相同。

*替代方案*：Django 行程內的計時執行緒（`threading.Timer`）—— `runserver` 自動重載與多執行緒下計時器可能重複或遺失，測試也難以控制時間；Celery／cron —— 需要額外服務與套件，本機示範不值得。皆不採用。

### D6. 送出與順位

`submit(student, question_id, round_number, answers)` 的檢查順序（決定回傳哪個訊息，對齊 SpecKit 002 rest-api 的判定順序）：

1. 登入與角色（輪詢與送出端點回 JSON 401／403，D9）。
2. 未分組 → 「你尚未被分配到組別」「請聯絡老師」。
3. 沒有未結束的活動 → 「目前沒有進行中的活動」；活動已結束 → 「活動已結束」「感謝參與」。
4. 題目不屬於目前活動 → 「此題目目前未開放作答」「請等待老師開放題目」。
5. 答案格式：答案數量須等於小題數；逐一去除前後空白後 1～500 字（Python `len`，以 code point 計，與 SpecKit 相同）；單題訊息「答案不可為空」／「答案最多 500 字，目前 N 字」，題組在前面加「第（k）小題」。
6. 進入 IMMEDIATE 交易：到期結算 → 題目或輪次已結束 →「本題搶答已結束，無法再送出答案」「請查看本題結果」；題目不是目前作答中的題目 →「此題目目前未開放作答」。
7. 本組在此輪已有送出 →「本組已送出過此題答案，每組每題只能送出一次」「送出後不可修改」。
8. `received_at = now`、`rank = 本輪已送出筆數 + 1`，寫入 `Submission` 與 `SubmissionPart`。

- IMMEDIATE 交易讓所有送出依序取得寫入鎖，因此「讀取筆數 → 寫入」之間不會被插隊，順位等於伺服器接受的順序、`received_at` 也依順位遞增。`(round, group_number)` 與 `(round, rank)` 唯一限制是第二道防線，萬一觸發就回報「本組已送出過此題答案」。
- 送出成功的回應只有「本組已送出」與本組答案，不含順位（`student-buzzer`「作答中的資訊隔離」）。
- 所屬組別一律從登入者查出；表單送來的 `round` 只用來辨識過期的畫面（為 `activity-extras` 的重新開放預作準備）。

### D7. 畫面資料與資訊隔離

- `views_model.py` 產生兩種資料：`StudentView(student)` 與 `TeacherView()`；樣板只從這兩者取值。
- `StudentView` 在作答中只查詢「本組」的送出；只有目前題目已結束時才查詢該輪全部送出，且只帶順位、組名、各小題答案，不帶送出時間與送出者。隔離由「查不到就不可能顯示」保證，並以測試檢查作答中的輪詢回應不含其他組的組名與答案。
- 目前活動＝最近一場開始的活動：沒有任何活動時學生看到「目前沒有進行中的活動」、老師看到開始面板；最近一場已結束時學生看到「活動已結束，感謝參與」，老師看到摘要與「開始新活動」（與 SpecKit 004 R2 相同）。
- 送出時間顯示為「開放後 x.x 秒」：`(received_at − opened_at)` 四捨五入到 0.1 秒（SpecKit 004 R9）。
- 答案與組名一律經 Django 樣板自動跳脫，以 `white-space: pre-wrap` 保留換行；超過 6 行的答案用 `<details>` 提供「展開完整答案」「收合答案」。

### D8. 頁面與路由

| 路徑 | 方法 | 角色 | 內容 |
|---|---|---|---|
| `/teacher/` | GET | 老師 | 搶答活動：狀態列、主要區（依階段為開始面板／開放表單／監控看板／結果看板＋開放表單／活動摘要＋開始面板）、題目清單；`?q=<題目>` 指定開放表單的題目 |
| `/teacher/activity/state/` | GET | 老師 | 輪詢（D9） |
| `/teacher/activity/start/` | POST | 老師 | 開始活動／開始新活動 |
| `/teacher/activity/open/` | POST | 老師 | 開放題目（`question`、`seconds`） |
| `/teacher/activity/close/` | POST | 老師 | 結束搶答（`question`） |
| `/teacher/activity/back-to-waiting/` | POST | 老師 | 回到等待畫面 |
| `/teacher/activity/end/` | POST | 老師 | 結束活動 |
| `/teacher/activity/questions/<id>/result/` | GET | 老師 | 已結束題目的結果看板片段（對話框內容，唯讀） |
| `/student/buzzer/` | GET | 學生 | 搶答頁 |
| `/student/buzzer/state/` | GET | 學生 | 輪詢（D9） |
| `/student/buzzer/submit/` | POST | 學生 | 送出答案（`question`、`round`、`answer_0`…`answer_9`） |

- 老師頁版面依 SpecKit 004 `ui-routes.md`：狀態列（階段、「已完成 N／M 題」、「已連線／連線中斷」、「結束活動」）常駐；1024px 以上以 CSS grid 分成左側題目清單（約 20rem）與右側主要區，較窄時單欄。
- 學生頁使用 `base.html`（全站頁首），內容區最上方一列為「課堂搶答」、組別標籤、「回學生首頁」（使用者選擇的做法）；組別標籤放在輪詢的區塊內，老師改組後會跟著更新。
- 學生首頁 `teams/student_home.html` 在已分組時加上「進入搶答」主要按鈕連到 `/student/buzzer/`。
- 開始面板的「前往題目管理」連到 `teacher_questions`、「前往組別管理」連到 `student_manage`（`/teacher/students/`）。

### D9. 即時同步：輪詢＋片段替換，操作以 fetch 送出

- 輪詢端點回傳 JSON：`version`、`server_now`（毫秒）、`html`（主要區塊的 HTML 片段）。`static/js/live-sync.js` 每 0.5 秒請求一次（前一個請求未完成時不重疊，2 秒逾時），只有 `version` 改變時才替換區塊。
- `version` 是畫面資料（D7 的 view model，不含目前時間）的雜湊，而不是 HTML 的雜湊：倒數文字由前端計算、CSRF 權杖每次產生的值都不同，若用 HTML 雜湊會每次都替換，打斷學生正在輸入的答案（`live-sync`「同步不打斷正在輸入的內容」）。
- 首次載入的頁面直接以伺服器端產生的完整 HTML 呈現（含當下的倒數文字與顏色），不必等第一次輪詢，因此重新整理時剩 3 秒會直接顯示橘色。
- 送出答案與所有老師操作都用 `fetch` POST，CSRF 權杖由頁面中的 `<meta>` 帶入 `X-CSRFToken` 標頭（片段中的表單因此不需要權杖）。成功時立即再輪詢一次；失敗時以既有錯誤元件顯示「原因＋修正方式」並保留輸入。送出期間按鈕停用並顯示「送出中…」（老師端「處理中…」）。
- 確認視窗沿用 `window.confirm`；確認文字由伺服器依當下狀態放在表單的 `data-op-confirm`（例如結束活動時的未開放題數），隨片段一起更新。不用既有的 `data-confirm`，因為 `confirm.js` 也會攔截同一個送出事件，會重複詢問。
- 替換區塊時保留帶有 `data-keep` 的輸入內容與游標（鍵值含題目與輪次，換題時不會帶入）、`<details data-keep-open>` 的展開狀態，以及 8 秒內顯示的操作錯誤（例如「本題搶答已結束」後畫面立即換成結果，錯誤仍看得到）。
- 斷線判定：連續 2 次輪詢失敗（網路錯誤、逾時或 5xx）就顯示斷線提示列並停用送出與操作，之後持續每 0.5 秒重試；任一次成功即移除提示並以最新狀態替換畫面。分頁切回前景（`visibilitychange`）時立即輪詢並重算倒數。
- 已結束題目的結果以 `<dialog>` 顯示，內容由結果端點取得，不在輪詢區塊內，所以不會被替換掉。

*替代方案*：htmx（`hx-trigger="every 500ms"`）—— 需新增套件，且預設會整塊替換，要額外處理才能保留學生正在輸入的內容；JSON API＋前端組畫面 —— 畫面邏輯會在樣板與 JavaScript 各寫一份。皆不採用。

### D10. 輪詢不寫 session；登入失效時回到登入頁

- 新增 `core.middleware.SessionMiddleware`（繼承 Django 的版本）取代設定中的原生 middleware：請求被標記為輪詢時，回應階段不儲存 session、不重設 cookie。因此輪詢不延長閒置時間（`user-auth`「閒置逾時」），也不寫資料庫。
- 輪詢與 fetch 端點使用新的裝飾器 `poll_endpoint(role, *, poll=None)`：標記為輪詢（預設 GET 視為輪詢；結果對話框端點傳入 `poll=False`）、加上 no-store；未登入或 session 已過期時回 JSON 401（含登入頁網址），角色不符回 JSON 403（「此功能僅限老師使用」／「此頁僅限學生使用」），不使用會寫入 messages 的重新導向。前端收到 401 就導向登入頁。
- 送出與老師操作屬於使用者操作，照常儲存 session（重新計算閒置時間）。

### D11. 鎖定檢查放在服務層的交易內

- 題目集鎖定沿用 change 2 預留的呼叫點（change 2 design D14）：改寫 `questions/locks.py` 的 `question_set_lock_error()`，有未結束的活動時回傳 `UserError("搶答活動進行中，無法變更題目集", "請先結束活動")`，否則回傳 `None`。change 2 已在「確認匯入」「重新匯入」「清除題目集」的服務開頭呼叫它，拒絕時資料不變。
- 確認匯入在開頭檢查之後還要呼叫 Google（數秒），期間老師若在另一個分頁開始活動，開頭的檢查就攔不到。因此在「以新題目集取代舊題目集」（`questions.services.confirm`）與「清除題目集」（`clear_question_set`）的資料庫交易內再呼叫一次 `ensure_unlocked()`（change 2 合併後的程式只在開頭呼叫，由 tasks 4.7 補上）。交易內被拒時，確認匯入已寫到試算表的標註保留、草稿回到未確認，與 change 2 其他確認失敗的處理相同。
- `activities.services.assert_group_change_allowed()`：先到期結算，再檢查是否有題目作答中，是則丟出「搶答作答中，請於本題結束後再調整組別」（409）。由 `teams.services` 的 `set_group_count`、`assign_group`、`self_select_group` 在各自的交易內呼叫。
- 因為檢查與變更在同一個 IMMEDIATE 交易內，「老師剛好在改組的同時開放題目」也會被序列化：先到者完成後，後到者看到的是新狀態。

### D12. 倒數元件（SpecKit 007）

- 共用樣板片段 `_countdown.html`：`<div class="countdown" data-phase="normal|urgent|expired" data-ends-at="…" data-expired-text="…">`，內含「剩餘時間」標籤與 `role="timer" aria-live="off"` 的數值。學生頁的歸零文字為「時間到，等待結果」，老師看板為「時間到，結算中」。
- 計算規則只在 `live-sync.js` 寫一次（兩端共用，`URGENT_SEC = 10`）：`remainingMs = max(0, endsAt − (Date.now() + offset))`、`remainingSec = ceil(remainingMs / 1000)`；`remainingMs = 0` → expired；`remainingSec ≤ 10` → urgent；其餘 normal。每 250 ms 更新一次。`offset` 由每次輪詢的 `server_now` 與請求來回的中點估算。伺服器首次產生頁面時以相同規則算出初始文字與 `data-phase`（Python 版本，與 JS 以同一組測試案例驗證）。
- 樣式：`.countdown__value { color: var(--color-primary) }`、`.countdown[data-phase="urgent"] .countdown__value { color: var(--color-accent) }`；不新增色彩。
- 學生作答頁的 `.answering-head`（題號＋倒數）為 `position: sticky; top: var(--answering-sticky-top, 0)`、不透明背景，`z-index` 低於斷線提示列；斷線提示列固定高度 `var(--connection-banner-h)`，顯示時在 `<body>` 加上 class，讓 `--answering-sticky-top` 變成提示列高度；作答框設 `scroll-margin-top: var(--answering-head-h)`，聚焦時不被固定列遮住。

### D13. SQLite 改用 WAL 模式

在 `DATABASES` 的 `OPTIONS` 加上 `init_command = "PRAGMA journal_mode=WAL;"`（Django 5.1 起支援）。WAL 讓讀取不會擋住寫入、寫入也不會擋住讀取：每秒約 22 次輪詢讀取時，送出與老師操作不必等讀取結束。`.gitignore` 既有的 `*.sqlite3-*` 已涵蓋 `-wal`、`-shm` 檔，不需新增。

*替代方案*：維持預設的 rollback journal —— 寫入在提交時必須等所有讀取結束，輪詢越多送出越慢，不採用。

### D14. 測試策略

- 時間：服務層一律透過 `activities.clock.now()` 取時間，測試以 `unittest.mock.patch` 控制，涵蓋時間到、結束時間點當下的送出、沒有人在線時的到期結算。
- 服務層單元測試：開始條件與單一交易回滾、狀態轉換表（D4）每一格、冪等、秒數邊界（4／5／600／601／60.5／空白／「六十」）、送出判定順序（D6）每一步、題組驗證、順位、題目結果、事件紀錄、兩種鎖定。
- 並行：以 `TransactionTestCase` 開 10 個執行緒同時送出，斷言順位 1–10 不重複且只有一筆順位 1；另測「時間到與手動結束同時」只結束一次。SQLite 的記憶體測試資料庫在多執行緒下會直接回報鎖定錯誤而不等待，因此 `settings_test.py` 改為以暫存資料夾中的檔案作為測試資料庫。
- 頁面與端點測試：權限（學生逐一請求所有老師端點、老師請求學生端點、未登入）、各階段的畫面文字、輪詢 JSON（版本在狀態不變時相同、改變時不同）、作答中學生輪詢回應不含他組組名與答案、送出回應不含順位、輪詢不延長 session 到期時間且過期後回 401。
- 倒數：Python 端的倒數規則以 SpecKit 007 `contracts/ui-countdown.md` 的表格逐列測試；JS 端的同一套規則與畫面互動列入人工驗證。
- 機敏資料：`core/tests/test_secrets.py` 擴充為也掃描輪詢與送出端點的回應。

## Risks / Trade-offs

- [到期即結算依賴「有請求進來」] → 所有讀寫路徑都先結算；`closed_at` 記為結束時間點，結果與即時結束相同；測試涵蓋沒有人在線的情況。
- [伺服器在作答中重新啟動時，本 change 會讓題目照常繼續，與 SpecKit「捨棄該題送出、回到等待開放」不同] → 這是 D1 規劃中 `activity-extras` 的範圍；在那之前 README 註明 Demo 期間不要重新啟動伺服器。
- [每秒約 22 次輪詢請求] → 輪詢只讀、不寫 session（D10）、SQLite 使用 WAL（D13）、版本不變時前端不重繪；README 人工驗證以 10 個分頁同時開啟檢查 1 秒內同步。
- [畫面互動依賴 JavaScript，且沒有瀏覽器自動化測試] → 伺服器端規則與 HTML 內容以 Django 測試涵蓋；輪詢、倒數變色、固定列、斷線提示、對話框列入 README 人工驗證清單逐項檢查。
- [裝置時鐘誤差與網路延遲影響倒數] → 以伺服器時間與請求來回中點估算差值；規格容許 1 秒誤差。
- [測試資料庫改為檔案會讓測試變慢] → 只影響執行時間（預估數秒），換來並行測試的可信度。

## Migration Plan

1. 把已含 `sheets-question-import` 的 `main` 合併到本 branch，依 tasks 1 對齊題目集模型（已完成）。
2. 新增 `activities` 的 migration（只有新資料表，不修改既有資料表）；`settings.py` 的 middleware 與 SQLite 選項變更不需要資料遷移。
3. 既有資料庫執行 `python manage.py migrate` 即可；要重來則刪除 SQLite 檔（含 `-wal`、`-shm`）後重跑 README 的初始化步驟。
4. 回滾：還原本 branch 的變更並刪除資料庫重建（本機示範用，沒有需要保留的正式資料）。
