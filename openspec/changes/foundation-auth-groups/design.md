# Design：基礎建設、登入權限與組別管理

## Context

- 動機見 `proposal.md`；行為規格見 `specs/`（`app-foundation`、`user-auth`、`account-management`、`group-management`、`teacher-navigation`）。
- repo 目前只有 `docs/`（課程需求與 Guided Notes 範本）與 `openspec/`，沒有任何程式碼，也還不是 git repo。
- 功能必須與 SpecKit 組一致。SpecKit 組使用 Node.js／React，我們使用 Django；**兩組只要求可觀察的行為一致，技術可以不同**。對齊來源是 SpecKit repo（`Ennn-1023/SE_project`）`main` 分支的 `specs/001-foundation-auth-groups/`（spec、`contracts/ui-routes.md`、`data-model.md`）、`specs/006-teacher-nav-annotation-paging/` 的導覽部分，以及 `frontend/src/styles/tokens.css`。
- 開發全程由 AI 代理完成，使用者負責審查文件與人工驗證；期限 2026-11-30 00:00，必須優先使用 Django 內建能力、少引入套件。
- 只在本機執行（`runserver`），不需要對外連線的伺服器。

## Goals / Non-Goals

**Goals：**

- 建立後續所有 change 共用的專案骨架、設定載入、樣板與樣式系統、測試方式。
- 以 Django 內建的認證與 session 機制實作 SpecKit 001 的帳號、登入、權限與組別行為。
- 一次定下會影響後續 change 的專案層級決定（見 D1、D12）。

**Non-Goals：**

- 即時同步（polling）、htmx、Google 串接：分別在 `buzzer-activity-core`、`sheets-question-import` 才加入。
- Django admin 後台：不啟用，避免出現規格以外的帳號建立或修改入口。
- 部署到正式環境（HTTPS、反向代理等）。

## Decisions

### D1. 專案層級決定（後續 change 沿用）

- **功能以 SpecKit 組的 spec 為準**；任何差異或新功能先與 SpecKit 組討論，再修改對應 change。
- 技術棧：Python 3.12、Django 5.2 LTS、SQLite、Django 樣板（伺服器端產生頁面），不採前後端分離。
- 即時同步採 polling（每 0.5 秒），在 `buzzer-activity-core` 實作。
- Google OAuth 的導回網址固定為 `/teacher/google/callback/`（本機 `http://localhost:8000/teacher/google/callback/`），在 `sheets-question-import` 實作。
- 版本控制：每個 change 一個 branch，完成並人工驗證後以 pull request 合併到 `main`。

**change 規劃**（依實作順序；以 SpecKit `main` 分支為準。SpecKit 的 006、007 是修改既有畫面的小功能，併入對應的 change）：

| 順序 | change | 對應 SpecKit | 範圍 |
|---|---|---|---|
| 1 | `foundation-auth-groups` | 001（F0–F2）＋006 導覽部分 | 專案骨架、帳號登入、組別、共用版面、老師側邊選單與學生管理頁 |
| 2 | `sheets-question-import` | 003＋006 標註逐題切換 | Google 授權、讀取學習單、網頁標註（一次一題）、隱藏標註、匯入題目集 |
| 3 | `buzzer-activity-core` | 002＋004（P1）＋007 | 活動流程、計時、開放與結束、送出、順位、結果、即時監控、活動結束摘要、作答頁倒數變色 |
| 4 | `sheets-writeback-csv-export` | 005（F10＋F11） | 寫回 Google 試算表（預覽、覆蓋確認、單一批次寫入）、匯出結果 CSV |
| 5 | `activity-extras` | 004（P2／P3） | 重新開放題目、伺服器重新啟動後的恢復、各組在線人數 |

寫回原學習單是課程的核心功能，所以排在加強功能（第 5 項）之前。SpecKit 已把歷史活動（F12）從 roadmap 移除，本專案也不做。

**後續 change 必須遵守的 SpecKit 規格重點**（避免做完再回頭改）：

- `sheets-question-import`：
  - 題目集保存來源試算表的 ID、名稱、分頁 ID、分頁名稱與連結，以及每個作答格在匯入當下的位置；讀取標註時，每個作答格都要能分辨「找到」「找不到」「重複」三種結果（005 寫回要用）。
  - 標註區一次只顯示一題（006）：「上一題」「下一題」與「第 X 題／共 N 題」；題號總覽可直接跳題，有錯的題目加「⚠」；新增題目後切到新題；刪除後顯示原本的下一題（刪最後一題則顯示新的最後一題）；上移、下移後仍停在同一題；指定格位進行中切題會先取消該步驟；點到屬於其他題的格子時提供「前往第 N 題」；格線上所有題目的角標都保留，目前這一題加外框；載入時預設第 1 題。
  - 內容放進本 change 已建立的 `/teacher/questions/`（題目管理）。
- `buzzer-activity-core`：
  - 開始活動時，在同一個交易內把上述來源資訊與每個小題的作答格位置複製到該場活動；之後重新匯入或清除題目集，不影響這場活動的寫回目標。資料模型從一開始就有「輪次」與「是否作廢」，讓寫回與匯出只讀取有效輪次；重新開放的操作本身在 `activity-extras` 加入。
  - 學生作答頁倒數（007）：以伺服器的結束時間計算，「分:秒」格式、不足 1 秒無條件進位；剩餘超過 10 秒為深藍（主色），顯示 `00:10` 起改為橘色（強調色），顏色與門檻和老師看板完全相同；歸零後顯示「時間到，等待結果」；題號與倒數那一列在捲動時固定在畫面頂端，不遮住作答欄位，斷線提示列出現時停在提示列下方。
  - 內容放進本 change 已建立的 `/teacher/`（搶答活動）；開始活動面板的「前往組別管理」連到 `/teacher/students/`。
- `sheets-writeback-csv-export`：不需要新的環境變數；匯出 CSV 不依賴 Google 帳號。CSV 防公式注入以 005 spec 為準，只在以 `=`、`@` 開頭的內容前加 `'`（SpecKit roadmap 仍寫 `= + - @`，但 005 的 Clarifications 已改定）。

*替代方案*：照 SpecKit 用 Node.js + React —— 使用者較熟 Django，且全端樣板能大幅減少前後端 API 與狀態同步的程式量，因此不採用。

### D2. 專案結構

```text
manage.py
requirements.txt          # 鎖定版本
.env.example              # 只有欄位名稱與說明，沒有值
buzzer/                   # Django 專案設定：settings.py、settings_test.py、urls.py、wsgi.py
core/                     # 設定檢查、錯誤頁、base 樣板、共用元件與 CSS、老師主頁與題目管理頁（先只有標題）
accounts/                 # User 模型、登入登出、鎖定、密碼、學生帳號管理、學生管理頁、init_teacher 指令
teams/                    # 組數設定、選組、指派、組別總覽
templates/                # 共用樣板（base、teacher_base＋側邊選單、元件、錯誤頁）
static/css/               # tokens.css（與 SpecKit 同值）、app.css（元件樣式）
static/js/side-menu.js    # 側邊選單的開關與鍵盤操作（原生 JavaScript，不引入套件）
```

組別的 app 名稱用 `teams`，避免與 Django 內建的 `auth.Group` 混淆。

### D3. 自訂使用者模型（必須在第一次 migrate 前設定）

`accounts.User` 繼承 `AbstractBaseUser`，`AUTH_USER_MODEL = "accounts.User"`，老師與學生共用一張表、以 `role` 區分（與 SpecKit 的 `users` 表相同概念）：

| 欄位 | 說明 |
|---|---|
| `account` | 唯一；存入前去除前後空白並轉大寫（學號或老師帳號） |
| `display_name` | 1–50 字元 |
| `role` | `TEACHER`／`STUDENT` |
| `password` | Django 雜湊（預設 PBKDF2） |
| `using_default_password` | 是否仍為學生預設密碼 |
| `group_number` | 可為空＝未分配；資料庫限制：只有學生可有值、且 ≥ 1 |
| `failed_login_count`、`failed_window_started_at`、`locked_until` | 登入失敗鎖定 |
| `session_version` | 老師重設密碼時加 1，用來讓該使用者所有 session 失效（D6） |
| `created_at`、`updated_at` | |

*替代方案*：使用內建 `User` 加上 profile 表 —— 學號大小寫正規化、角色與鎖定欄位都要另外處理，且「選組」的條件式更新需要跨表，較複雜。

### D4. 設定載入與啟動檢查

- `buzzer/settings.py` 啟動時以 python-dotenv 讀取 repo 根目錄的 `.env`（若存在），再由一個 `load_config()` 檢查所有必要與選填設定（規則見 `app-foundation` spec）。任一項不合格就丟出 `ImproperlyConfigured`，訊息只列設定名稱與規則。因為所有 `manage.py` 指令都會載入 settings，所以 `runserver`、`migrate`、`test` 都會先經過檢查。
- 環境變數名稱與 SpecKit 對齊；Django 需要的簽章金鑰命名為 `DJANGO_SECRET_KEY`（對應 SpecKit 的 `SESSION_SECRET`）。
- `DJANGO_DEBUG` 預設 `false`，`ALLOWED_HOSTS` 固定為 `localhost`、`127.0.0.1`、`[::1]`。
- 測試使用 `buzzer/settings_test.py`：在載入基本設定前，用 `secrets` 於執行時隨機產生所有必要設定值。**repo 中不寫任何測試用密碼**；測試從 settings 讀出預設密碼來使用。

### D5. 靜態檔：WhiteNoise

非除錯模式下 `runserver` 不會提供靜態檔，因此加入 WhiteNoise 中介層。如此本機也能以 `DJANGO_DEBUG=false` 執行，錯誤時不會顯示 Django 的除錯頁（符合「錯誤訊息不含內部細節」）。

*替代方案*：預設開啟 DEBUG —— 會在錯誤時顯示堆疊追蹤與設定，違反 spec。`runserver --insecure` —— 容易忘記加參數。

### D6. 登入、鎖定與 session

- 自訂登入 view（不使用內建 `LoginView`），流程：正規化帳號 → 查使用者 → 若在鎖定期間，回覆剩餘分鐘數（無條件進位）→ 驗證密碼 → 失敗則在交易中更新失敗次數與視窗 → 成功則歸零並呼叫 `django.contrib.auth.login()`。
- 帳號不存在時也執行一次密碼雜湊，讓回應時間與「密碼錯誤」相近，避免從時間差推測帳號是否存在。
- 鎖定只針對存在的帳號（與 SpecKit 相同）。
- Session 使用 Django 資料庫 session：`SESSION_COOKIE_AGE = SESSION_IDLE_MINUTES × 60`、`SESSION_SAVE_EVERY_REQUEST = True`，每次請求都重新計算閒置時間，達到「閒置逾時」。
- 登出用 POST，只清除當下的 session。
- **重設密碼讓所有裝置登出，自己改密碼則不登出任何裝置**（與 SpecKit 相同）：Django 每次請求都會比對 session 中的「session 驗證摘要」，摘要不符就視為登出。Django 預設用密碼雜湊算摘要，改密碼就會登出所有裝置；因此 `User` 改用 `session_version` 欄位計算摘要。老師重設密碼時 `session_version + 1`，該學生所有 session 立即失效；使用者自己改密碼時不動 `session_version`，所有裝置維持登入。不需要另外記錄 session 清單。
- 老師重設密碼時一併清除登入失敗次數與鎖定（與 SpecKit 相同）。
- 登入與修改密碼的 view 加上 `sensitive_post_parameters`，確保錯誤報告不含密碼。

*替代方案*：照 SpecKit 自建 `sessions` 表 —— Django 已內建等效機制，自建只會增加程式量與出錯機會。

### D7. 權限檢查

- 兩個裝飾器 `teacher_required`、`student_required`：未登入導向 `/login/`；角色不符時回 403 頁，分別顯示「此功能僅限老師使用」或「此頁僅限學生使用」，提示「請回到首頁，或以正確的帳號登入」，並附回首頁按鈕（文字與 SpecKit 006 的畫面合約相同）。
- 所有會改變資料的操作都用 POST，並套用相同裝飾器；CSRF 保護使用 Django 預設。

### D8. 頁面路由（對應 SpecKit 001 與 006 的 `ui-routes.md`）

| 路徑 | 方法 | 角色 | 內容 |
|---|---|---|---|
| `/` | GET | — | 依登入狀態與角色導向（老師 `/teacher/`、學生 `/student/`） |
| `/login/` | GET／POST | 所有人 | 登入頁；已登入者依角色導向 |
| `/logout/` | POST | 已登入 | 登出 |
| `/teacher/` | GET | 老師 | 老師主頁「搶答活動」；本 change 只有標題與一句說明，內容在 `buzzer-activity-core` 加入 |
| `/teacher/questions/` | GET | 老師 | 「題目管理」；本 change 只有標題與一句說明，內容在 `sheets-question-import` 加入 |
| `/teacher/students/` | GET | 老師 | 「學生管理」：由上而下為建立學生與學生清單（含重設密碼）、組別管理（組數、總覽、指派） |
| `/teacher/students/create/` | POST | 老師 | 建立學生帳號 |
| `/teacher/students/<id>/reset-password/` | POST | 老師 | 重設學生密碼 |
| `/teacher/groups/count/` | POST | 老師 | 設定組數 |
| `/teacher/groups/assign/` | POST | 老師 | 指派組別或改回未分配 |
| `/student/` | GET | 學生 | 學生首頁：組別狀態與選組 |
| `/student/group/` | POST | 學生 | 自選組別 |
| `/account/password/` | GET／POST | 已登入 | 修改自己的密碼 |

POST 成功後一律重新導向（Post/Redirect/Get）回 `/teacher/students/` 或來源頁，成功訊息以 Django messages 顯示；驗證失敗則重新顯示表單與錯誤。因為整頁重新產生，學生清單與組別管理兩個區塊自然同步（`teacher-navigation` 的「學生管理畫面」）。

- 先建立「搶答活動」「題目管理」兩個只有標題的頁面，是為了讓選單從第一個 change 起就固定為三項（SpecKit 006 要求恰好三項），後續 change 只填內容、不改選單與網址。
- SpecKit 的 `/teacher/activity` 只為了他們的舊書籤而轉址到 `/teacher`；我們沒有舊網址，不做這個轉址。
- 沒有 `/dev` 這類開發工具頁面；開啟不存在的網址一律顯示 404 頁「找不到這個頁面」。後續 change 若需要假資料，以管理指令匯入，不做網頁介面。

### D9. 組別的並行安全

- `teams.GroupSettings` 為單列設定（id 固定為 1，`group_count` 0–50），在 migration 中建立初始值 0。
- **學生選組**：在交易中讀取目前組數並檢查範圍，再以條件式更新「只有 `group_number` 仍為空時才寫入」。若更新 0 筆，代表已被老師指派，回報目前組別。這一步就是 spec 的「以處理當下的狀態為準」。
- **調降組數**：在同一交易中查詢是否有 `group_number > N'` 的學生，有則拒絕並列出。
- SQLite 設定 `transaction_mode = "IMMEDIATE"` 與較長的 `timeout`：交易一開始就取得寫入鎖，避免讀轉寫時出現「database is locked」。這也為後續搶答的「伺服器處理順序決定順位」做準備。

### D10. 錯誤訊息與 UI 風格

- 錯誤一律由同一個樣板元件呈現：欄位或操作、原因、修正方式。表單驗證訊息以「原因＋修正方式」撰寫，欄位名稱由元件帶出。
- 自訂 403、404、500 樣板；404 標題為「找不到這個頁面」，500 只顯示一般說明。
- `static/css/tokens.css` **直接複製 SpecKit `main` 分支最新的 `tokens.css` 數值**（色票、字級、間距、圓角、觸控尺寸，以及 007 新增的 `--connection-banner-h`、`--answering-head-h`，後兩者在 `buzzer-activity-core` 才用到）；`app.css` 以這些變數寫按鈕（主要深藍、強調珊瑚橘、危險紅）、輸入框、卡片、錯誤訊息、頁首。不使用 Tailwind，避免引入 Node 工具鏈。
- 頁首與 SpecKit 相同：左側「課程搶答系統」，右側顯示「姓名（帳號）」（老師的姓名固定為「老師」）、「修改密碼」、「登出」；老師畫面在「課程搶答系統」之前多一個三條線選單按鈕（D13）。`base.html` 在頁首最左側留一個 block，只有 `teacher_base.html` 會填入選單按鈕。
- mobile-first：基本樣式以手機為準，以 640px、1024px 為斷點；`html`、`body` 用 `overflow-x: clip` 防止水平捲動（與 SpecKit 007 相同；不用 `hidden`，否則之後作答頁倒數列的固定效果會失效），寬表格放在可自行捲動的區塊內。

### D11. 測試策略

- 單一指令 `python manage.py test`（使用 `settings_test`）。
- 每個 spec scenario 至少對應一個測試：設定檢查（以假的環境變數呼叫 `load_config()`）、登入與鎖定（以可控制的時間驗證 15 分鐘視窗）、權限（逐一以學生身分請求所有老師操作）、建立學生（大小寫重複、格式邊界）、密碼（規則、重設後其他 session 失效）、組別（範圍、條件式更新、調降組數）。
- 另有一項測試掃描回應內容與紀錄，確認不含測試時產生的密碼與金鑰。
- 側邊選單：以樣板測試驗證結構（三個老師頁面都有「開啟選單」按鈕、選單依序三項、目前項目有 `aria-current="page"`、學生首頁與修改密碼頁沒有選單、`/dev` 回 404）。開關、Esc、焦點循環、減少動態效果屬於瀏覽器行為，本專案沒有瀏覽器自動化測試工具，改列入人工驗證清單。
- RWD（360px、375px、1440px）與外觀一致性以人工驗證，步驟寫在 README。

### D12. 本機同時開多個身分

Django 以 cookie 記住登入，同一瀏覽器的所有分頁共用同一份 cookie。README 說明 Demo 方式：老師用 `http://localhost:8000`，學生用 `http://127.0.0.1:8000` 或其他瀏覽器／設定檔（所有 Chrome 無痕視窗共用同一份 cookie，只能算一個身分）。

### D13. 老師端側邊選單（對應 SpecKit 006）

- `templates/teacher_base.html` 繼承 `base.html`，三個老師頁面都使用它；學生頁面與修改密碼頁繼續用 `base.html`，因此不會出現選單。
- 頁首左側放 `<button type="button">` 三條線按鈕（至少 44×44px），`aria-label` 隨狀態為「開啟選單」／「關閉選單」，並設定 `aria-expanded`、`aria-controls`。
- 選單是 `role="dialog"`、`aria-modal="true"`、`aria-label="老師功能選單"` 的面板，寬 `min(80vw, 18rem)`、高度佔滿視窗，從左側以 `transform` 滑入；另有半透明遮罩蓋住其餘畫面。選單左上角、與頁首按鈕同一位置放「關閉選單」按鈕（× 圖示），因為選單會蓋住頁首按鈕。
- 三個項目為一般連結：「搶答活動」`/teacher/`、「題目管理」`/teacher/questions/`、「學生管理」`/teacher/students/`。目前項目由伺服器依網址判斷（搶答活動須完全相符，其餘以前綴判斷），加上 `aria-current="page"` 與背景色加粗體。
- `static/js/side-menu.js`（約 60 行原生 JavaScript）：開關選單、打開時焦點移到第一個項目、Tab／Shift+Tab 在選單內循環、Esc 與點遮罩關閉、關閉後焦點回到三條線按鈕。點選項目時直接換頁，新頁面的選單預設是關閉的。
- `@media (prefers-reduced-motion: reduce)` 時取消滑入動畫。

*替代方案*：只用 CSS（核取方塊切換）—— 做不到 Esc 關閉、焦點移動與循環，不符合 spec。使用前端框架或 UI 套件 —— 只為三個連結不值得引入。

## Risks / Trade-offs

- [`AUTH_USER_MODEL` 若在第一次 migrate 後才設定，必須重建資料庫] → 列為第一批任務，在任何 migrate 之前完成。
- [自訂 session 驗證摘要（`session_version`）覆寫了 Django 的內部方法 `_get_session_auth_hash`] → Django 版本鎖在 5.2.x；測試直接驗證「重設後所有裝置登出」與「自己改密碼後其他裝置仍登入」，升級時若行為改變會立刻發現。
- [SQLite 同時寫入可能逾時] → IMMEDIATE 交易模式加上逾時設定；本專案規模（約 10 組、1 位老師）遠低於上限。
- [沒有 Tailwind，外觀可能與 SpecKit 有細微差異] → 色票與尺寸完全沿用，人工對照 SpecKit 的 Demo 畫面驗證。
- [啟動檢查在 settings 載入時執行，任何指令缺設定都會失敗] → 這正是 spec 的要求；`.env.example` 與 README 清楚列出必填項目，測試則由 `settings_test` 自動產生。
- [期限緊，SpecKit 全部功能約 130 條需求，且仍在持續新增（006、007）] → 本 change 只用 Django 內建機制，不自製 session 或密碼雜湊；第一個 change 完成後再評估後續速度。每個 change 開始前先比對 SpecKit `main` 是否有新的 spec。
- [側邊選單的鍵盤與焦點行為沒有自動化測試] → 列入 README 人工驗證清單逐項檢查。

## Migration Plan

全新專案，沒有既有資料。啟動順序寫入 README：建立虛擬環境並安裝套件 → 複製 `.env.example` 為 `.env` 並填值 → `python manage.py migrate` → `python manage.py init_teacher` → `python manage.py runserver`。若需要重來，刪除 SQLite 檔再重跑上述步驟。

## Open Questions

（無。原本的「修改自己的密碼後其他裝置是否登出」已由 SpecKit 的實作確認：其他裝置維持登入。）