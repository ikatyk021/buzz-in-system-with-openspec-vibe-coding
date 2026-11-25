# 課程搶答系統（OpenSpec 組）

「Vibe Coding 課堂搶答系統」的 OpenSpec 版本。功能與 SpecKit 組（[Ennn-1023/SE_project](https://github.com/Ennn-1023/SE_project)）一致，技術改用 Django 全端（伺服器端產生頁面）。只在本機執行，不架設對外連線的伺服器。

- 規格與規劃：`openspec/`（每個 change 的 proposal、specs、design、tasks）
- 目前完成：`foundation-auth-groups`（帳號登入、學生帳號、組別、老師側邊選單）
- 後續：題目匯入（Google 試算表）、搶答活動、答案寫回與 CSV 匯出，規劃見 `openspec/changes/foundation-auth-groups/design.md` 的 D1

## 環境需求與安裝

需要 **Python 3.12**。以下指令在 repo 根目錄的 PowerShell 執行（macOS／Linux 把 `.venv\Scripts\` 換成 `.venv/bin/`）。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 設定 `.env`

所有密碼與金鑰都只放在 `.env`（已列在 `.gitignore`，不會進 repo）。先複製範本再填值：

```powershell
Copy-Item .env.example .env
```

| 設定 | 必填 | 規則 |
|---|---|---|
| `DJANGO_SECRET_KEY` | 是 | 至少 32 字元。可用 `python -c "import secrets; print(secrets.token_urlsafe(48))"` 產生 |
| `STUDENT_DEFAULT_PASSWORD` | 是 | 全班學生的預設密碼，4–64 字元 |
| `TEACHER_INITIAL_PASSWORD` | 是 | 老師帳號的初始密碼，8–64 字元 |
| `TEACHER_ACCOUNT` | 否 | 老師帳號名稱，4–20 個英文字母或數字，預設 `teacher` |
| `SESSION_IDLE_MINUTES` | 否 | 閒置幾分鐘自動登出，5–1440，預設 120 |
| `DATABASE_PATH` | 否 | SQLite 檔案路徑，預設 `db.sqlite3` |
| `DJANGO_DEBUG` | 否 | `true` 或 `false`，預設 `false` |

缺少必填設定或格式不符時，任何 `manage.py` 指令都會拒絕執行，並列出出錯的設定名稱與規則（不會顯示設定值）。

## 初始化與啟動

```powershell
python manage.py migrate
python manage.py init_teacher
python manage.py runserver
```

- `init_teacher` 依 `TEACHER_ACCOUNT`／`TEACHER_INITIAL_PASSWORD` 建立老師帳號；帳號已存在時不做任何修改（不會覆蓋改過的密碼）。系統不提供任何註冊頁面。
- 開啟 <http://localhost:8000>，以老師帳號登入後會直接進入「搶答活動」頁。
- 要重來：停止伺服器、刪除 `db.sqlite3`，再從 `migrate` 開始。

## 執行測試

```powershell
python manage.py test
```

測試自動使用 `buzzer/settings_test.py`：所需的密碼與金鑰在執行時隨機產生，不需要 `.env`，repo 中也沒有任何測試用密碼。

## 本機 Demo：同時開啟老師與多組學生

登入狀態存在瀏覽器的 cookie 裡，**同一個瀏覽器（含它的所有分頁）同時只能登入一個身分**。要同時操作老師與多位學生，請讓每個身分使用不同的 cookie：

| 身分 | 開啟方式 |
|---|---|
| 老師 | 一般瀏覽器開 `http://localhost:8000` |
| 學生 1 | 同一個瀏覽器改開 `http://127.0.0.1:8000`（網址不同，cookie 分開） |
| 學生 2 | Chrome 的無痕視窗開 `http://localhost:8000` |
| 學生 3 | 另一個瀏覽器（Edge、Firefox）或另一個 Chrome 設定檔 |

注意：Chrome 的所有無痕視窗共用同一份 cookie，只能算一個身分；要更多學生，請改用不同的瀏覽器設定檔，或同一設定檔分別開 `localhost` 與 `127.0.0.1`。

## 人工驗證清單（foundation-auth-groups）

從全新的資料庫開始（刪除 `db.sqlite3` → `migrate` → `init_teacher` → `runserver`）。括號內是對應的 spec。

### 1. 主要流程
- [ ] 老師登入後直接看到「搶答活動」頁（teacher-navigation）
- [ ] 按左上角三條線 → 左側滑出選單，依序為「搶答活動」「題目管理」「學生管理」，目前所在項目為深藍底白色粗體
- [ ] 選「學生管理」→ 建立學生 `b1101 王小明`、`B1102 李小華`，顯示「已建立 B1101 王小明」，清單中組別為「未分配」、密碼為「預設密碼」（account-management）
- [ ] 組別管理把組數設為 3 → 出現第 1–3 組（各 0 人），兩位學生都在「未分組」（group-management）
- [ ] 學生 1 用 `b1101`（小寫也可以）＋預設密碼登入 → 學生首頁顯示「尚未分組」與第 1–3 組按鈕，沒有任何要求修改密碼的提示
- [ ] 學生 1 選第 2 組 → 顯示「你在第 2 組」，選組按鈕消失
- [ ] 學生 2 選第 3 組；老師重新整理學生管理頁 → 第 2、3 組各 1 人，學生清單的組別同步更新
- [ ] 老師把 B1101 改到第 1 組，再改回「未分配」→ 學生 1 重新整理後又可以自選
- [ ] 學生 1 修改密碼（目前密碼＋兩次新密碼）→ 顯示「密碼已更新，下次登入請使用新密碼」；老師清單中 B1101 變成「已自訂」
- [ ] 老師對 B1101 按「重設密碼」→ 先跳確認視窗 → 學生 1 的所有分頁重新整理後都回到登入頁；用預設密碼可登入，舊的自訂密碼不行

### 2. 錯誤與邊界
- [ ] 登入：錯誤密碼與不存在的帳號都顯示「帳號或密碼錯誤」；未填密碼顯示「請輸入密碼」（user-auth）
- [ ] 同一帳號連續輸錯 5 次 → 顯示「嘗試次數過多，請 15 分鐘後再試」，此時輸入正確密碼也無法登入
- [ ] 建立學生：`ab1`、`B11 03`、只有空白的姓名都被拒絕，錯誤訊息說明原因與允許格式，已填的其他欄位保留；再建一次 `b1101` 顯示「學號 B1101 已存在」
- [ ] 組數輸入 `-1`、`51`、`2.5`、空白都被拒絕；第 3 組有人時把組數改成 2 → 被拒絕並列出第 3 組的成員
- [ ] 已分組的學生無法自行換組（顯示「你已分組，如需更換請洽老師」）
- [ ] 修改密碼：少於 8 字元、與預設密碼相同、兩次不一致、目前密碼錯誤，都各自顯示對應的錯誤
- [ ] 學生在網址列輸入 `http://127.0.0.1:8000/teacher/students/` → 顯示「此功能僅限老師使用」與「回到首頁」；老師開 `/student/` → 「此頁僅限學生使用」
- [ ] 開 `/dev` 或任何不存在的網址 → 「找不到這個頁面」
- [ ] 登出後按瀏覽器「上一頁」再操作 → 被導回登入頁，操作沒有生效；同一學生在另一個瀏覽器的登入不受影響

### 3. 側邊選單（teacher-navigation）
- [ ] 點遮罩、按選單左上角的「關閉選單」（×）、按 Esc 都會收起選單並停留在原頁面，焦點回到三條線按鈕
- [ ] 打開選單時焦點在第一個項目；連續按 Tab／Shift+Tab 只在選單內循環
- [ ] 系統設定開啟「減少動態效果」時，選單直接出現、沒有滑入動畫
- [ ] 學生首頁與修改密碼頁（老師、學生身分都看）沒有三條線按鈕

### 4. 版面與外觀（app-foundation）
- [ ] 用瀏覽器開發者工具把寬度設為 360px、375px、1440px：每一頁都沒有左右捲動，選單在 360px 也能完整使用
- [ ] 按鈕與連結的點擊範圍至少 44×44px
- [ ] 米白底色、深藍主要按鈕、珊瑚橘選組按鈕，與 SpecKit 組的畫面對照一致（頁首顯示「姓名（帳號）」、「修改密碼」、「登出」）
- [ ] 啟動前把 `.env` 的 `STUDENT_DEFAULT_PASSWORD` 刪掉再執行 `python manage.py runserver` → 拒絕啟動並指出 `STUDENT_DEFAULT_PASSWORD`，訊息中沒有任何設定值

## 專案結構

```text
manage.py                 # 管理指令（test 會自動改用測試設定）
buzzer/                   # Django 專案設定：config.py（設定檢查）、settings.py、settings_test.py、urls.py
core/                     # 錯誤格式、權限檢查、側邊選單、老師主頁與題目管理頁
accounts/                 # 使用者模型、登入登出與鎖定、密碼、學生帳號與學生管理頁、init_teacher
teams/                    # 組數設定、學生自選組別、老師指派、組別總覽
templates/                # 樣板（base、teacher_base、元件、錯誤頁）
static/css/               # tokens.css（與 SpecKit 同值）、app.css
static/js/                # side-menu.js（側邊選單）、confirm.js（確認視窗）
openspec/                 # OpenSpec 規格與 change
docs/                     # Guided Notes 範本（課程需求 PDF 不進 repo）
```
