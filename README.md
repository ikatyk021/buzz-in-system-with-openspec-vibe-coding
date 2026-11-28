# 課程搶答系統（OpenSpec 組）

「Vibe Coding 課堂搶答系統」的 OpenSpec 版本。功能與 SpecKit 組（[Ennn-1023/SE_project](https://github.com/Ennn-1023/SE_project)）一致，技術改用 Django 全端（伺服器端產生頁面）。只在本機執行，不架設對外連線的伺服器。

## 功能

**老師**

- 學生管理：以學號與姓名建立學生帳號、重設學生密碼、設定組數並指派組別。
- 題目管理：連結自己的 Google 帳號，讀取 Google 試算表學習單，在格子上點選每題的題目格與作答格（支援單題與題組），預覽後匯入題目集；之後重新匯入會帶回上次的標註，插入或刪除列也能跟著格子移動。
- 搶答活動：開始活動、逐題開放並設定作答秒數、即時看板（各組順位、送出時間、送出者、答案、在線人數）、結束搶答、重新開放已結束的題目、結束活動與本場摘要。
- 保存結果：把搶答成功組別的答案寫回原學習單的作答格（先預覽，作答格已有內容時可選擇覆蓋或略過）、匯出結果 CSV。

**學生**

- 登入、修改密碼、尚未分組時自選組別。
- 搶答頁：以組別送出答案（每組每題一次）、作答倒數、結果揭曉。

**共通**

- 老師與學生畫面在 1 秒內同步；斷線時顯示提示並暫停操作，恢復後自動回到正確畫面。
- 作答中重新啟動伺服器時，該題這一輪的送出捨棄並回到等待開放，可再次開放。
- 閒置逾時自動登出、連續輸錯密碼鎖定、所有權限由伺服器端檢查。
- 手機與電腦版面（360px 起不需左右捲動），外觀與 SpecKit 組相同（米白底、深藍主色、珊瑚橘強調色）。

技術：Python 3.12、Django 5.2、SQLite、Google Sheets API（OAuth）。即時同步採每 0.5 秒輪詢。

## OpenSpec 文件

- `openspec/specs/`：系統目前的完整規格，共 16 份 spec。
- `openspec/changes/archive/`：依序完成的 5 個 change，每個都有 `proposal.md`（為什麼做、做什麼）、`design.md`（技術決策）、`tasks.md`（實作步驟）與 `specs/`（這個 change 對規格的增修）。

| 順序 | change | 對應 SpecKit | 範圍 |
|---|---|---|---|
| 1 | `2026-11-25-foundation-auth-groups` | 001＋006 導覽部分 | 專案骨架、帳號登入、組別、共用版面、老師側邊選單與學生管理頁 |
| 2 | `2026-11-26-sheets-question-import` | 003＋006 標註逐題切換 | Google 授權、讀取學習單、網頁標註、隱藏標註、匯入題目集 |
| 3 | `2026-11-26-buzzer-activity-core` | 002＋004（P1）＋007 | 活動流程、開放與結束、送出與順位、結果、即時監控、作答倒數 |
| 4 | `2026-11-26-sheets-writeback-csv-export` | 005 | 答案寫回 Google 試算表、匯出結果 CSV |
| 5 | `2026-11-26-activity-extras` | 004（P2／P3） | 重新開放題目、伺服器重新啟動後的恢復、各組在線人數 |

專案層級的決定與 change 規劃見 `openspec/changes/archive/2026-11-25-foundation-auth-groups/design.md` 的 D1。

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
| `GOOGLE_CLIENT_ID` | 否（成組） | Google OAuth 用戶端 ID，以 `.apps.googleusercontent.com` 結尾 |
| `GOOGLE_CLIENT_SECRET` | 否（成組） | Google OAuth 用戶端密鑰 |
| `GOOGLE_TOKEN_ENCRYPTION_KEY` | 否（成組） | 加密保存 Google 授權的金鑰：base64、解碼後恰好 32 bytes |

三個 `GOOGLE_*` 必須**全部填寫或全部留空**。全部留空時系統照常運作，只有「題目管理」顯示「系統尚未設定 Google 試算表串接」；只填部分會拒絕啟動。取得方式見下一節。

缺少必填設定或格式不符時，任何 `manage.py` 指令都會拒絕執行，並列出出錯的設定名稱與規則（不會顯示設定值）。

## Google Cloud OAuth 用戶端設定（題目匯入用）

老師要用自己的 Google 帳號授權系統讀寫學習單，Google 規定網站必須先登記一個 OAuth 用戶端。整個系統只需設定一次（免費、約 10 分鐘）：

1. 到 [Google Cloud Console](https://console.cloud.google.com/) 建立一個專案（名稱隨意）。
2. 「API 和服務 → 程式庫」搜尋 **Google Sheets API** 並啟用。
3. 設定 OAuth 同意畫面（新版介面為「Google Auth Platform」）：
   - 使用者類型選「外部」，應用程式名稱與聯絡信箱填自己的。
   - 範圍不必另外新增，系統授權時會要求 `openid`、`email` 與試算表讀寫（`https://www.googleapis.com/auth/spreadsheets`）。
   - 發布狀態維持「測試」，並在「測試使用者」加入要用來連結的 Google 帳號。
4. 「憑證 → 建立憑證 → OAuth 用戶端 ID」：
   - 應用程式類型選「網頁應用程式」。
   - 「已授權的重新導向 URI」新增 `http://localhost:8000/teacher/google/callback/`（必須完全相同，結尾的 `/` 也要）。
5. 把「用戶端 ID」「用戶端密鑰」填進 `.env` 的 `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`。若有下載 `client_secret*.json`，不要放進 repo（`.gitignore` 已排除），也不要貼到任何對話或文件。
6. 產生加密金鑰並填入 `GOOGLE_TOKEN_ENCRYPTION_KEY`：

   ```powershell
   python -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
   ```

7. 重新啟動 `runserver`。老師一律用 **`http://localhost:8000`** 開啟系統再連結 Google（用 `127.0.0.1` 開啟時系統會提示改用 localhost，因為 Google 只接受登記過的網址）。

注意事項：

- 「測試」模式下，**已加入「測試使用者」的帳號**連結時會看到「Google 尚未驗證這個應用程式」，按「繼續」即可；授權每 7 天失效一次，屆時系統顯示「Google 帳號授權已失效」，重新連結即可。
- 若 Google 顯示「已封鎖存取權：「…」未完成 Google 驗證程序」與「錯誤 403：access_denied」，而且沒有「繼續」可按，代表**登入的這個 Google 帳號不在測試使用者名單中**：到 Google Cloud Console 的「Google Auth Platform → 目標對象（Audience）→ 測試使用者」按「新增使用者」，加入畫面上顯示的那個 Google 帳號，儲存後等一兩分鐘再按一次「連結 Google 帳號」。（測試使用者也可以在舊版介面的「OAuth 同意畫面」頁面最下方設定。）
- 學習單上的標註只有**建立它的 Google Cloud 專案**讀得到（與 SpecKit 組相同）。請一直使用同一個專案與 OAuth 用戶端，換專案後舊標註無法帶回；同一份學習單上 SpecKit 組系統的標註與我們的互不影響。
- 換掉 `GOOGLE_TOKEN_ENCRYPTION_KEY` 後，已保存的授權無法解密，老師需重新連結。
- 學習單必須是原生 Google 試算表：上傳的 `.xlsx` 請先在 Google 試算表中選「檔案 → 儲存為 Google 試算表」。確認匯入時需要該試算表的**編輯**權限（只有檢視權限時可以讀取與標註，但無法匯入）。

## 初始化與啟動

```powershell
python manage.py migrate
python manage.py init_teacher
python manage.py runserver
```

- `init_teacher` 依 `TEACHER_ACCOUNT`／`TEACHER_INITIAL_PASSWORD` 建立老師帳號；帳號已存在時不做任何修改（不會覆蓋改過的密碼）。系統不提供任何註冊頁面。
- 開啟 <http://localhost:8000>，以老師帳號登入後會直接進入「搶答活動」頁。
- 同一個資料庫一次只啟動一個 `runserver`：每個 `runserver` 啟動時都會取消作答中的題目（見「搶答活動 Demo 流程」的注意事項），第二個伺服器會取消第一個伺服器正在作答的題目。
- 要重來：停止伺服器、刪除 `db.sqlite3` 與同一資料夾的 `db.sqlite3-wal`、`db.sqlite3-shm`（SQLite 的 WAL 模式檔案，執行中會自動產生），再從 `migrate` 開始。

## 執行測試

```powershell
python manage.py test
```

共 552 個測試，涵蓋帳號與權限、組別、標註與匯入規則、搶答流程與順位、倒數、寫回與 CSV、伺服器重新啟動後的恢復等伺服器端行為。測試自動使用 `buzzer/settings_test.py`：所需的密碼與金鑰（含 Google 設定）在執行時隨機產生，不需要 `.env`，repo 中也沒有任何測試用密碼。所有 Google 呼叫都由記憶體中的假 Google（`google_sheets/testing.py`）取代，測試絕不連網；若有呼叫漏掉替身，測試會直接失敗。

## 本機 Demo：同時開啟老師與多組學生

登入狀態存在瀏覽器的 cookie 裡，**同一個瀏覽器（含它的所有分頁）同時只能登入一個身分**。要同時操作老師與多位學生，請讓每個身分使用不同的 cookie：

| 身分 | 開啟方式 |
|---|---|
| 老師 | 一般瀏覽器開 `http://localhost:8000` |
| 學生 1 | 同一個瀏覽器改開 `http://127.0.0.1:8000`（網址不同，cookie 分開） |
| 學生 2 | Chrome 的無痕視窗開 `http://localhost:8000` |
| 學生 3 | 另一個瀏覽器（Edge、Firefox）或另一個 Chrome 設定檔 |

注意：Chrome 的所有無痕視窗共用同一份 cookie，只能算一個身分；要更多學生，請改用不同的瀏覽器設定檔，或同一設定檔分別開 `localhost` 與 `127.0.0.1`。

## 搶答活動 Demo 流程

1. 老師登入 →「題目管理」連結 Google 帳號、貼上學習單連結，在格子上依序點選每題的題目格與作答格，預覽後確認匯入。可使用 `docs/` 的兩份範例學習單（單題、題組）：上傳到自己的 Google 雲端硬碟後，以「檔案 → 儲存為 Google 試算表」轉成原生試算表。
2. 「學生管理」建立學生、設定組數並分組（或讓學生登入後自選組別）。學生以學號與 `.env` 的 `STUDENT_DEFAULT_PASSWORD` 登入。
3. 學生登入 → 學生首頁按「進入搶答」，畫面顯示「目前沒有進行中的活動，請等待老師開始」。
4. 老師在「搶答活動」頁確認題目集與參與組別 → 按「開始活動」，學生畫面變成「等待老師開放題目」。
5. 開放表單預設第 1 題（可在右側／下方的題目清單「選擇此題」改選），秒數預設 60 → 按「開始搶答」。
6. 學生輸入答案按「送出答案」；老師看板即時顯示各組順位、送出時間、送出者與答案（**作答中請勿投影老師畫面**）。
7. 時間到由系統結束，或老師按「結束搶答」→ 老師看到結果看板、學生看到結果揭曉。
8. 直接按「開始搶答」開放系統預選的下一題，或按「回到等待畫面」。
9. 要讓某一題重答：在題目清單按該題的「查看結果」→ 對話框下方設定秒數並按「重新開放」→ 確認後各組都可重新送出；新一輪結束時取代原本的結果（原結果保留在系統紀錄中，但不再顯示、寫回或匯出）。
10. 按「結束活動」→ 顯示本場摘要，可查看各題結果；之後可「開始新活動」。
11. 保存結果：開始活動後，「搶答活動」頁上方的「寫回 Google 試算表」會先預覽每個作答格將寫入的答案，確認後一次寫入；「匯出結果 CSV」下載各題各組的順位、送出時間與答案（不含學生姓名與學號，不需要 Google 帳號）。結束活動後，摘要下方的「保存本場結果」也有這兩個按鈕。

注意：

- **伺服器重新啟動**：題目作答中停止並重新啟動 `runserver`（包含修改程式碼觸發的自動重新載入）時，該題這一輪的送出全部捨棄、活動回到等待開放（與 SpecKit 相同）；老師畫面顯示「伺服器重新啟動，第 N 題作答已取消，可重新開放」（重新開放的題目則恢復原結果），學生畫面回到「等待老師開放題目」。其他階段重新啟動不影響任何資料，主控台會在取消時印出同一段提示。
- **在線人數**：開始活動面板與老師看板顯示各組開著搶答頁的人數（最近 5 秒內有連線就算在線）。瀏覽器會放慢背景分頁（Chrome 分頁隱藏 5 分鐘後約每分鐘才連線一次），手機切到其他 App 時也會暫停，這些學生會暫時顯示為離線，切回搶答頁後 1 秒內恢復。
- 活動進行中（開始活動後到結束活動前）無法重新匯入或清除題目集；題目作答中無法調整組別或組數。
- **寫回**：作答格不要放公式，「已有內容」以格子顯示的文字判斷，結果是空字串的公式會被當成空白而直接寫入。開啟預覽後伺服器若重新啟動，預覽會失效，重新按「寫回 Google 試算表」即可（確認前一定會重新比對，不會寫錯）。大量刪除列後，若匯入時的位置超出分頁範圍，勾選寫入可能顯示「暫時無法連線到 Google 試算表」。

## 專案結構

```text
manage.py                 # 管理指令（test 會自動改用測試設定）
buzzer/                   # Django 專案設定：config.py（設定檢查）、settings.py、settings_test.py、urls.py
core/                     # 錯誤格式、權限檢查（含輪詢端點）、輪詢不寫 session 的 middleware、側邊選單
accounts/                 # 使用者模型、登入登出與鎖定、密碼、學生帳號與學生管理頁、init_teacher
teams/                    # 組數設定、學生自選組別、老師指派、組別總覽
google_sheets/            # Google 串接層：OAuth、Sheets API、權杖加密、試算表標註的編碼與定位、測試用假 Google
questions/                # 題目管理頁、標註規則與草稿、題目集、題目操作紀錄
activities/               # 搶答活動：活動與輪次資料、活動控制與送出服務（含重新開放）、老師活動頁、學生搶答頁、輪詢端點、倒數規則、在線人數、啟動時的重新啟動恢復（自訂 runserver）
results/                  # 結果寫回與匯出：最近一場活動的有效結果、寫回預覽與確認、CSV、寫回／匯出紀錄
templates/                # 樣板（base、teacher_base、元件、錯誤頁）
static/css/               # tokens.css（與 SpecKit 同值）、app.css
static/js/                # side-menu.js（側邊選單）、confirm.js（確認視窗）、annotation.js（標註編輯器）、submit-once.js（防止連按）、
                          # live-sync.js（輪詢與倒數）、student-buzzer.js（學生送出）、teacher-activity.js（老師操作與結果對話框）、
                          # result-export.js（寫回對話框與 CSV 下載）
openspec/                 # OpenSpec 規格與 change
docs/                     # 範例學習單（單題、題組）；課程需求 PDF 不進 repo
```
