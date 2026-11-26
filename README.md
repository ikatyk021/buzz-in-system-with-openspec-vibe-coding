# 課程搶答系統（OpenSpec 組）

「Vibe Coding 課堂搶答系統」的 OpenSpec 版本。功能與 SpecKit 組（[Ennn-1023/SE_project](https://github.com/Ennn-1023/SE_project)）一致，技術改用 Django 全端（伺服器端產生頁面）。只在本機執行，不架設對外連線的伺服器。

- 規格與規劃：`openspec/`（每個 change 的 proposal、specs、design、tasks）
- 目前完成：`foundation-auth-groups`（帳號登入、學生帳號、組別、老師側邊選單）、`sheets-question-import`（Google 試算表串接、互動標註與題目匯入）
- 後續：搶答活動、答案寫回與 CSV 匯出，規劃見 `openspec/changes/archive/2026-11-25-foundation-auth-groups/design.md` 的 D1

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
- 要重來：停止伺服器、刪除 `db.sqlite3`，再從 `migrate` 開始。

## 執行測試

```powershell
python manage.py test
```

測試自動使用 `buzzer/settings_test.py`：所需的密碼與金鑰（含 Google 設定）在執行時隨機產生，不需要 `.env`，repo 中也沒有任何測試用密碼。所有 Google 呼叫都由記憶體中的假 Google（`google_sheets/testing.py`）取代，測試絕不連網；若有呼叫漏掉替身，測試會直接失敗。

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

## 人工驗證清單（sheets-question-import）

前置：完成上一節的 Google Cloud 設定；把 `docs/` 的兩份範例 xlsx 上傳到自己的雲端硬碟，各用「檔案 → 儲存為 Google 試算表」轉成原生試算表（原本的 xlsx 留著，用於「上傳的 Excel」情境）。括號內是對應的 spec。

### 1. Google 帳號（google-sheets-integration、app-foundation）
- [ ] `.env` 的三個 `GOOGLE_*` 全部留空並啟動 → 題目管理顯示「系統尚未設定 Google 試算表串接」「請聯絡系統管理者」，沒有連結按鈕；學生管理照常可用
- [ ] 只填兩個 `GOOGLE_*` 再執行 `python manage.py runserver` → 拒絕啟動並指出缺少的設定名稱，訊息中沒有任何設定值
- [ ] 三個都填好後，用 `http://127.0.0.1:8000` 開題目管理按「連結 Google 帳號」→ 顯示「Google 帳號連結只能從 localhost 開啟」
- [ ] 用 `http://localhost:8000` 按「連結 Google 帳號」，在 Google 頁面按取消 → 回到題目管理顯示「未完成 Google 帳號連結，請再試一次」
- [ ] 再按一次，同意時取消勾選試算表權限（Google 有顯示勾選框時）→「需要同意存取 Google 試算表，才能匯入學習單」
- [ ] 再按一次並全部同意 → 「已完成 Google 帳號連結」與「已連結 Google 帳號：<你的帳號>」；網址列沒有 `code=`；`runserver` 主控台的回呼紀錄中 `code=`、`state=` 顯示為 `[已遮蔽]`

### 2. 讀取與標註：單題範例（question-import、question-annotation）
- [ ] 貼上 Google 文件連結（`https://docs.google.com/document/d/...`）→ 不連線，直接顯示「請貼上 Google 試算表連結」與範例網址
- [ ] 貼上未轉檔的 xlsx 連結 → 「這個檔案不是 Google 試算表格式（可能是上傳的 Excel 檔）」與轉檔方式
- [ ] 貼上單題範例的連結 → 顯示「學習單」分頁的格子：欄 A、B、C…、列 1、2、3…，C5～F5 為一個合併格並顯示第 1 題文字
- [ ] 按「新增題目」→ 畫面切到新題、提示「請點選第 1 題的題目格」→ 點 C5 → 提示「請點選第 1 題的作答格」→ 點 G5 → 格子上 C5「題1」、G5「答1」，卡片顯示作答格「學習單!G5」
- [ ] 依序標好 6 題（題號自動為 1～6）；標註區一次只顯示一題，「第 X 題／共 6 題」正確，第 1 題「上一題」、第 6 題「下一題」不可按
- [ ] 題號總覽點「4」直接跳到第 4 題；格子上所有題目的角標都在，只有目前這一題的角標有外框
- [ ] 在第 2 題按「指定作答格」後按「下一題」，再點任一格 → 步驟已取消，該格只被選取、沒有被指定
- [ ] 在第 2 題（沒有進行中的步驟）點第 4 題的作答格 → 選取格資訊顯示它是第 4 題的作答格，並有「前往第 4 題」，按下後切到第 4 題
- [ ] 在第 2 題按「下移」→ 仍是同一題，位置變成「第 3 題／共 6 題」；刪除第 3 題 → 顯示原本的下一題；刪除最後一題 → 顯示新的最後一題
- [ ] 指定作答格時點 G5（第 1 題的作答格）→「G5 已是第 1 題的作答格，請先移除原本的標註」；指定題目格時點空白格 →「… 沒有文字，題目格必須有題目內容」
- [ ] 把第 2 題題號改成「1」→ 總覽的第 2 題出現「⚠」並顯示「題號「1」重複」；改回不重複後「⚠」立即消失
- [ ] 第 4 題只點題目格就按「預覽匯入」→ 列出「第 4 題缺少作答格」，不進入預覽；總覽第 4 題有「⚠」
- [ ] 縮放按「－」「＋」可在 50%～200% 之間切換，頁面本身沒有左右捲動
- [ ] 標註幾題後關閉分頁，幾分鐘內回到題目管理 → 進度還在，目前題目為第 1 題
- [ ] 同一份草稿開兩個分頁，各改一題 → 後改的分頁顯示「此學習單已在其他視窗修改」與「重新載入」
- [ ] 補完後「預覽匯入」→ 顯示「共 6 題、6 個作答格」與每題位置 →「確認匯入」→「已匯入 6 題」；快速連按兩次確認，題目集仍只有 6 題
- [ ] 打開該試算表「檔案 → 版本記錄」：匯入前後所有儲存格的內容、格式與附註都沒有改變（question-set、google-sheets-integration）

### 3. 題組、取代與帶回（question-import、question-set）
- [ ] 讀取題組範例：第 1、2 題「改為題組」各 2 小題（題目 C 欄、作答 H 欄，標籤「（1）」「（2）」），可試「設定共同題幹」；第 3、4 題單題（作答 G 欄）→ 預覽顯示「共 4 題、6 個作答格」與「確認匯入後將取代目前的題目集（…，6 題）」→ 按「返回修改」題目集不變 → 再預覽並確認
- [ ] 在題組範例第 3 列上方插入 2 列 → 按「重新匯入」→「已帶回上次的標註（4 題）」，位置都順延 2 列（例如 H5→H7）
- [ ] 刪除 G 欄後「重新匯入」→ 提醒「第 3 題的作答格已不存在，請重新指定」「第 4 題的作答格已不存在，請重新指定」，兩題在總覽上有「⚠」
- [ ] 讀取後在試算表修改某個被標註的題目格文字，再按「確認匯入」→「學習單在標註期間被修改」「請重新讀取並確認標註」，題目集不變
- [ ] 請同學把一份試算表只以「檢視者」分享給你：可以讀取與標註，按「確認匯入」→「你連結的 Google 帳號沒有這份試算表的編輯權限，無法保存標註」，題目集不變、標註保留
- [ ] 「清除題目集」→ 先跳確認視窗 →「尚未匯入任何題目，請貼上學習單連結開始匯入」；再讀取同一份學習單 →「已帶回上次的標註（N 題）」

### 4. 中斷與權限
- [ ] 「中斷 Google 連結」→ 先跳確認視窗 → 回到未連結，「重新匯入」不可按，目前題目集仍在；到 Google 帳號的「[第三方連結](https://myaccount.google.com/connections)」確認本應用程式已移除
- [ ] 學生帳號開 `http://127.0.0.1:8000/teacher/questions/` → 「此功能僅限老師使用」

### 5. 版面（teacher-navigation、question-annotation）
- [ ] 1440px：學習單格子在左、標註區在右；頁面沒有左右捲動，格子在自己的區塊內捲動
- [ ] 360px、375px：頁面沒有左右捲動，標註區在畫面下方；按「指定作答格」時面板自動收合、點完格子後自動展開；收合列有「預覽匯入」；可完整完成題組範例 4 題 6 格的標註與匯入
- [ ] 所有按鈕（含題號總覽、上一題／下一題、縮放）點擊範圍至少 44×44px

## 專案結構

```text
manage.py                 # 管理指令（test 會自動改用測試設定）
buzzer/                   # Django 專案設定：config.py（設定檢查）、settings.py、settings_test.py、urls.py
core/                     # 錯誤格式、權限檢查、側邊選單、老師主頁
accounts/                 # 使用者模型、登入登出與鎖定、密碼、學生帳號與學生管理頁、init_teacher
teams/                    # 組數設定、學生自選組別、老師指派、組別總覽
google_sheets/            # Google 串接層：OAuth、Sheets API、權杖加密、試算表標註的編碼與定位、測試用假 Google
questions/                # 題目管理頁、標註規則與草稿、題目集、題目操作紀錄
templates/                # 樣板（base、teacher_base、元件、錯誤頁）
static/css/               # tokens.css（與 SpecKit 同值）、app.css
static/js/                # side-menu.js（側邊選單）、confirm.js（確認視窗）、annotation.js（標註編輯器）、submit-once.js（防止連按）
openspec/                 # OpenSpec 規格與 change
docs/                     # Guided Notes 範本（課程需求 PDF 不進 repo）
```
