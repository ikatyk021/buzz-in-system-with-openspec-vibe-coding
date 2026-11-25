# Tasks：基礎建設、登入權限與組別管理

> 規格見 `specs/`，做法見 `design.md`（以 D1～D13 標示）。每個任務的驗證方式寫在該任務中。

## 1. 專案初始化與版本控制

- [x] 1.1 在 repo 根目錄執行 `git init`（預設分支 `main`），建立 `.gitignore`：`.env`、`.venv/`、`__pycache__/`、`*.sqlite3`、`staticfiles/`、`client_secret*.json`、`docs/requirements.pdf`（課程文件，內含助教聯絡資料，不公開）；設定 remote `origin` 為 `https://github.com/ikatyk021/buzz-in-system-with-openspec-vibe-coding.git`。驗證：`git remote -v` 顯示該網址，建立一個測試用 `.env` 後 `git status` 不會列出它。
- [x] 1.2 以 `py -3.12 -m venv .venv` 建立虛擬環境；建立 `requirements.txt`，鎖定 Django 5.2.x、python-dotenv、whitenoise 的確切版本並安裝。驗證：`python -m django --version` 顯示 5.2.x。
- [x] 1.3 依 design D2 建立 Django 專案 `buzzer` 與 app `core`、`accounts`、`teams`，不安裝 `django.contrib.admin`。驗證：目錄結構與 D2 相同，`INSTALLED_APPS` 不含 admin。
- [x] 1.4 經使用者確認後，把 `openspec/`、`docs/` 的兩份範本 xlsx 與 `.gitignore` 提交為 `main` 的第一個 commit，再建立並切換到 branch `foundation-auth-groups`。驗證：`git log` 有該 commit，`git branch --show-current` 顯示 `foundation-auth-groups`。

## 2. 設定載入與啟動檢查（app-foundation）

- [x] 2.1 實作 `load_config()`（design D4）：以 python-dotenv 讀取 `.env`，檢查必填 `DJANGO_SECRET_KEY`（≥32 字元）、`STUDENT_DEFAULT_PASSWORD`（4–64）、`TEACHER_INITIAL_PASSWORD`（8–64），選填 `TEACHER_ACCOUNT`（4–20 英數字，預設 `teacher`）、`SESSION_IDLE_MINUTES`（5–1440 整數，預設 120）、`DATABASE_PATH`、`DJANGO_DEBUG`（預設 false）；不合格時丟出 `ImproperlyConfigured`，只列名稱與規則。驗證：單元測試涵蓋「缺少必要設定」「格式不符」「選填使用預設值」三個 scenario，並斷言錯誤訊息不含任何設定值。
- [x] 2.2 在 `settings.py` 套用設定結果：`SECRET_KEY`、`DEBUG`、`ALLOWED_HOSTS`（localhost、127.0.0.1、[::1]）、SQLite（`DATABASE_PATH`、`transaction_mode = "IMMEDIATE"`、逾時）、`TIME_ZONE = "Asia/Taipei"`、`LANGUAGE_CODE = "zh-hant"`、WhiteNoise 中介層（design D5、D9）。驗證：`DJANGO_DEBUG=false` 執行 `runserver` 時，頁面能正常載入 CSS。
- [x] 2.3 建立 `buzzer/settings_test.py`：載入基本設定前，用 `secrets` 於執行時隨機產生所有必要設定值；repo 中不寫任何測試用密碼。驗證：刪除或改名 `.env` 後，`python manage.py test --settings=buzzer.settings_test` 仍可執行。
- [x] 2.4 建立 `.env.example`：列出所有設定名稱、是否必填與規則說明，值一律留空。驗證：檔案中每個 `KEY=` 等號後都沒有內容。
- [x] 2.5 撰寫 README 的「環境需求與安裝」：Python 3.12 虛擬環境、安裝套件、複製 `.env.example` 為 `.env` 並填值、`migrate`、`runserver`、測試指令。驗證：依 README 在全新的 clone 上可啟動到登入頁（此時登入功能尚未完成，看到頁面即可）。

## 3. UI 風格系統與錯誤頁（app-foundation）

- [x] 3.1 建立 `static/css/tokens.css`，所有變數的值與 SpecKit `main` 分支最新的 `frontend/src/styles/tokens.css` 完全相同（含 007 新增的 `--connection-banner-h`、`--answering-head-h`）；建立 `static/css/app.css`：主要（深藍）、強調（珊瑚橘）、危險（紅）三種按鈕，以及輸入框、卡片、錯誤訊息、頁首，mobile-first，以 640px、1024px 為斷點；`html`、`body` 用 `overflow-x: clip`（design D10）。驗證：逐項比對兩份 tokens 的值一致；所有按鈕與連結的最小高度為 44px。
- [x] 3.2 建立 `templates/base.html`：頁首最左側留一個給選單按鈕的 block（預設為空），接著是「課程搶答系統」，登入後右側顯示「姓名（帳號）」、「修改密碼」連結、「登出」按鈕（POST 表單）；含 Django messages 區塊。驗證：樣板測試確認已登入時頁首含這三項、未登入時不含；以瀏覽器 375px 寬度開啟無水平捲動。
- [x] 3.3 建立共用錯誤元件（欄位或操作、原因、修正方式）與表單錯誤的呈現方式，表單錯誤時保留已填內容（密碼欄除外）。驗證：測試送出含錯誤欄位的表單，回應同時包含欄位名稱、原因與修正說明。
- [x] 3.4 建立 403、404、500 樣板；404 標題為「找不到這個頁面」，500 只顯示一般說明與回首頁按鈕。驗證：在 `DEBUG=False` 下以測試觸發例外，回應不含「Traceback」、檔案路徑或 SQL；請求 `/dev` 回 404 且含「找不到這個頁面」。

## 4. 使用者模型與老師初始化（user-auth）

- [x] 4.1 在任何 `migrate` 之前，建立 `accounts.User`（design D3）並設定 `AUTH_USER_MODEL`；manager 負責帳號去除前後空白並轉大寫；資料庫限制「只有學生可有 `group_number`，且 ≥ 1」。驗證：`migrate` 成功；模型測試涵蓋帳號正規化、老師不得有組別、組別不得為 0。
- [x] 4.2 建立管理指令 `python manage.py init_teacher`：以 `TEACHER_ACCOUNT`／`TEACHER_INITIAL_PASSWORD` 建立老師帳號，已存在時不改任何資料。驗證：測試涵蓋「第一次初始化」與「老師改過密碼後再次初始化，密碼不變」。
- [x] 4.3 README 加入 `init_teacher` 步驟（在 `migrate` 之後、`runserver` 之前）。驗證：依 README 執行後，可用 `.env` 中的老師帳號密碼登入（登入功能完成後檢查）。

## 5. 登入、登出與權限（user-auth）

- [x] 5.1 實作 `/login/` 與 `/`（design D6、D8）：帳號正規化、成功依角色導向（老師 `/teacher/` 搶答活動主頁、學生 `/student/`）、已登入者開登入頁或 `/` 時依角色導向、未登入開 `/` 導向登入頁、失敗一律「帳號或密碼錯誤」、未填欄位時指出欄位、帳號不存在時也做一次密碼雜湊、套用 `sensitive_post_parameters`。驗證：測試涵蓋 `user-auth` spec 中「帳號密碼登入與角色導向」與「登入失敗不透露帳號是否存在」的所有 scenario。
- [x] 5.2 實作登入失敗鎖定：15 分鐘視窗內第 5 次失敗鎖定 15 分鐘、告知剩餘分鐘數（無條件進位）、鎖定期間正確密碼也拒絕、成功歸零、視窗過期後重新計算；計數更新在交易中完成。驗證：以可控制時間的測試涵蓋「第 5 次失敗後鎖定」「鎖定期間輸入正確密碼」「鎖定期滿」。
- [x] 5.3 實作 `/logout/`（POST，只清除當下 session）與閒置逾時（`SESSION_COOKIE_AGE`、`SESSION_SAVE_EVERY_REQUEST`）。驗證：測試「登出後再請求老師頁被導向登入頁」「兩個 client 登入同一帳號，一個登出後另一個仍可使用」「session 超過閒置時間後被導向登入頁」。
- [x] 5.4 實作 `teacher_required`、`student_required` 與角色不符的 403 頁（design D7）：學生看到「此功能僅限老師使用」與回首頁按鈕，老師開學生頁看到「此頁僅限學生使用」，未登入者導向 `/login/`。驗證：測試以學生身分逐一請求所有 `/teacher/...` 路由（GET 與 POST）皆被拒且資料不變；未登入請求 `/teacher/`、`/teacher/questions/`、`/teacher/students/`、`/student/`、`/account/password/` 皆導向登入頁。
- [x] 5.5 建立三個老師頁面並套用 `teacher_required`（design D8）：`/teacher/`（標題「搶答活動」）、`/teacher/questions/`（標題「題目管理」）只放標題與一句說明；`/teacher/students/`（標題「學生管理」）由上而下放「建立學生帳號與學生清單」「組別管理」兩個區塊的位置，內容由 6、7 組任務填入；頁面上不放前往其他老師畫面的按鈕。驗證：測試老師登入後落在 `/teacher/` 且頁面含「搶答活動」；三個頁面老師皆可開啟、學生皆被拒並顯示「此功能僅限老師使用」與提示「請回到首頁，或以正確的帳號登入」。
- [x] 5.6 建立 `templates/teacher_base.html` 與 `static/js/side-menu.js`（design D13，`teacher-navigation` spec）：三條線按鈕（`aria-label`「開啟選單」／「關閉選單」、`aria-expanded`、`aria-controls`、44×44px）、`role="dialog"` 選單（寬 `min(80vw, 18rem)`、遮罩、左上角「關閉選單」按鈕）、依序三個連結、目前項目 `aria-current="page"` 加背景色與粗體；JS 處理開關、焦點移到第一項、Tab 循環、Esc 與點遮罩關閉、焦點回到按鈕；`prefers-reduced-motion: reduce` 時不播動畫。驗證：樣板測試確認三個老師頁面都有選單按鈕與依序三項、各頁的目前項目正確、學生首頁與修改密碼頁（老師與學生身分皆測）沒有選單按鈕；開關與鍵盤行為列入 8.2 人工驗證清單。

## 6. 學生帳號與密碼（account-management）

- [x] 6.1 在 `/teacher/students/` 加入建立學生表單與 `/teacher/students/create/`：學號去空白後 4–20 英數字並轉大寫、姓名去空白後 1–50 字元、學號重複（不分大小寫）時顯示「學號 X 已存在」、成功顯示「已建立 學號 姓名」，密碼設為預設密碼、組別未分配、`using_default_password = True`。驗證：測試涵蓋 `account-management` spec 中「老師逐一建立學生帳號」與「學號與姓名的驗證」的所有 scenario（含連按兩次只建立一個）。
- [x] 6.2 在 `/teacher/students/` 加入學生清單：學號、姓名、組別或「未分配」、是否仍使用預設密碼；寬表格放在可自行捲動的區塊。驗證：測試「檢視學生清單」scenario；375px 寬度頁面本身無水平捲動。
- [x] 6.3 實作 `/account/password/`：需目前密碼、新密碼 8–64 字元、不得等於學生預設密碼、兩次一致；成功後 `using_default_password = False`，`session_version` 不變，所有裝置維持登入（design D6）。驗證：測試涵蓋「修改成功」「目前密碼錯誤」「新密碼不合規」「修改密碼不影響其他裝置」四個 scenario，以及老師也能修改自己的密碼。
- [x] 6.4 在學生清單加入「重設密碼」按鈕與 `/teacher/students/<id>/reset-password/`（POST，含確認）：密碼回到預設、`using_default_password = True`、`session_version + 1`、清除登入失敗次數與鎖定（design D6）。驗證：測試「重設忘記的密碼」——兩個 client 的既有 session 都失效，預設密碼可登入、舊密碼不行；被鎖定的學生重設後可立即登入。
- [x] 6.5 確認學生登入後不會被要求或提示修改密碼，且系統沒有名單匯入、刪除帳號、修改姓名的入口。驗證：測試學生以預設密碼登入後直接到 `/student/` 且頁面無改密碼提示；URL 設定中不存在上述功能路由。

## 7. 組別管理（group-management）

- [x] 7.1 建立 `teams.GroupSettings`（單列，id 固定為 1，`group_count` 0–50），以 migration 建立初始值 0。驗證：`migrate` 後資料庫有且只有一筆組數 0 的設定。
- [x] 7.2 在 `/teacher/students/` 的組別管理區塊加入設定組數與 `/teacher/groups/count/`：0–50 整數；調降時若被移除的組別有成員則拒絕並列出組別與成員（design D9）。驗證：測試涵蓋「設定組數」「組數不合法」「被移除的組別仍有成員」「被移除的組別沒有成員」。
- [x] 7.3 在 `/teacher/students/` 的組別管理區塊加入指派組別與 `/teacher/groups/assign/`：可指派到 1–N 或改回未分配。驗證：測試涵蓋「調整組別」與「改回未分配後重新自選」，以及 `teacher-navigation` 的「建立學生後可立即分組」「調整組別後清單同步」。
- [x] 7.4 在 `/teacher/students/` 的組別管理區塊加入組別總覽：每組編號、成員（學號、姓名）、人數，以及未分組名單。驗證：測試「檢視總覽」scenario 的人數與名單正確。
- [x] 7.5 實作 `/student/` 三種狀態與 `/student/group/` 自選組別：交易中讀取組數並檢查範圍，以「`group_number` 仍為空才寫入」的條件式更新，0 筆時回報目前組別；已分組顯示「你已分組，如需更換請洽老師」。驗證：測試涵蓋 `group-management` spec 中「學生在未分配時自選組別」「選組以處理當下的狀態為準」「學生首頁顯示組別狀態」的所有 scenario。

## 8. 整合驗證與交付

- [x] 8.1 新增機敏資料掃描測試：以 `settings_test` 產生的預設密碼、老師密碼與金鑰，掃描登入失敗、改密碼失敗、403、404、500 等回應內容與紀錄輸出，皆不得出現。驗證：測試通過。
- [x] 8.2 README 加入「本機 Demo：同時開啟老師與多組學生」（design D12）與人工驗證清單（對應五份 spec 的 scenario，含 360px／375px／1440px RWD、對照 SpecKit 畫面的外觀檢查，以及側邊選單的開關、點遮罩、Esc、「關閉選單」按鈕、Tab 循環、焦點回到按鈕、減少動態效果）。驗證：依清單可從全新資料庫完成「老師登入（落在搶答活動）→ 用選單進入學生管理 → 建立 2 位學生 → 設定組數 → 學生各自選組 → 老師調整組別 → 學生改密碼 → 老師重設密碼」。
- [x] 8.3 執行 `python manage.py test --settings=buzzer.settings_test` 並記錄結果；交由使用者依人工驗證清單操作。驗證：自動測試全數通過，使用者回報人工驗證結果。
- [x] 8.4 經使用者確認後推送 branch `foundation-auth-groups` 並在 GitHub 開 pull request，說明對應的 SpecKit 功能（001 與 006 的導覽部分）。驗證：GitHub 上可看到該 PR。

## Workflow follow-up

- PR 合併後執行 archive，讓五份 spec 進入 `openspec/specs/`，作為後續 change 的基準。