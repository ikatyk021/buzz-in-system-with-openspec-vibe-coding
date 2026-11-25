# Proposal：基礎建設、登入權限與組別管理

## Why

本專案要完成「Vibe Coding 課堂搶答系統」，而課程規定 OpenSpec 組與 SpecKit 組的系統功能必須一致。後續所有功能（Google 試算表題目匯入、搶答活動、答案寫回）都依賴「誰是老師、誰是學生、學生屬於哪一組」，所以第一步先建立專案骨架、帳號登入與組別管理，功能範圍對應 SpecKit 組的 `001-foundation-auth-groups`（roadmap 的 F0／F1／F2），以及 SpecKit 後來在 `006-teacher-nav-annotation-paging` 改版的老師端導覽（老師主頁改為搶答活動、側邊選單、學生管理頁）。

## What Changes

- 建立 Django 全端專案骨架（Python 3.12、Django 5.2 LTS、SQLite、Django 樣板），所有機敏設定只來自環境變數；提供 `.env.example`（只有欄位名稱）、`.gitignore` 與單一測試指令。
- 啟動檢查：缺少必要設定或格式不符時拒絕啟動，只列出設定名稱、不顯示設定值。
- 共用 UI 風格系統：與 SpecKit 組相同的米白底色、撞色按鈕色票，mobile-first RWD（320–1920px 無水平捲動、可點擊元件至少 44×44px），所有錯誤訊息以一致格式說明「哪個欄位或操作、原因、如何修正」。
- 帳號與登入：
  - 老師帳號由系統初始化指令建立，帳號名稱與初始密碼來自環境變數；不提供任何註冊方式。
  - 老師在網頁上逐一建立學生帳號，只需輸入學號與姓名；帳號＝學號、密碼＝全班統一的預設密碼（環境變數）、組別＝未分配。
  - 登入、登出、依角色導向（老師進入「搶答活動」主頁、學生進入學生首頁）、所有權限由伺服器端檢查。
  - 登入失敗一律顯示相同訊息；同一帳號 15 分鐘內失敗 5 次鎖定 15 分鐘；閒置 2 小時登出。
- 密碼維護：所有使用者可修改自己的密碼；老師可把學生密碼重設回預設密碼，並讓該學生所有裝置登出。
- 組別管理：老師設定組數 N（0–50），組別以 1–N 編號、人數不限；學生未分配時可自選一組，之後只能由老師調整；老師可檢視組別總覽與未分組名單。
- 老師端導覽（SpecKit 006）：所有老師畫面的頁首左上角有三條線選單按鈕，按下後從左側滑出選單，固定依序列出「搶答活動」「題目管理」「學生管理」；學生帳號與組別管理放在「學生管理」畫面。本 change 建立這三個畫面與選單，其中「搶答活動」「題目管理」只有標題與說明，內容由後續 change 加入。不提供任何模擬老師操作的開發工具畫面。
- 本機示範說明：同一瀏覽器只能登入一個身分，README 說明如何同時開啟老師與多組學生（不同瀏覽器／設定檔，或 `localhost` 與 `127.0.0.1`）。
- 不在範圍內（與 SpecKit 001 相同）：學生名單批次匯入、刪除學生帳號、修改學生姓名。題目匯入、搶答活動、即時同步等屬於後續 change。

## Capabilities

### New Capabilities

- `app-foundation`：啟動設定檢查、機敏設定只來自環境變數、一致的錯誤訊息格式、UI 風格系統與 RWD。
- `user-auth`：老師帳號初始化、登入與登出、依角色導向、伺服器端權限檢查、閒置逾時、登入失敗鎖定。
- `account-management`：老師建立學生帳號與檢視學生清單、使用者修改自己的密碼、老師重設學生密碼。
- `group-management`：組數設定、學生自選組別、老師指派或改回未分配、組別總覽。
- `teacher-navigation`：老師主頁為搶答活動、老師畫面的側邊選單、學生管理畫面、不提供開發工具畫面。

### Modified Capabilities

（無。這是專案的第一個 change，`openspec/specs/` 目前沒有任何 capability。）

## Impact

- **程式碼**：在 repo 根目錄新增 Django 專案（`manage.py`、專案設定套件、`accounts` 與 `teams` 等 app、共用樣板與靜態檔，以及側邊選單用的一小段原生 JavaScript）。
- **相依套件**：Django 5.2 LTS、python-dotenv（讀取 `.env`）、WhiteNoise（非除錯模式下提供靜態檔）；版本鎖定在 `requirements.txt`。
- **環境變數**：`DJANGO_SECRET_KEY`、`STUDENT_DEFAULT_PASSWORD`、`TEACHER_INITIAL_PASSWORD`（必填）；`TEACHER_ACCOUNT`、`SESSION_IDLE_MINUTES`、`DATABASE_PATH`、`DJANGO_DEBUG`（選填）。實際值只放在 `.env`，不進 repo。
- **對齊來源**：SpecKit 組 repo `Ennn-1023/SE_project` 的 `main` 分支：`specs/001-foundation-auth-groups/`（spec、data-model、ui-routes）、`specs/006-teacher-nav-annotation-paging/`（spec 與 `contracts/ui-routes.md` 的導覽部分）與 `frontend/src/styles/tokens.css`（色票）。
- **版本控制**：GitHub repo `ikatyk021/buzz-in-system-with-openspec-vibe-coding`；本 change 在獨立 branch 開發，完成後以 pull request 合併。
- **後續 change**：`sheets-question-import`（SpecKit 003）、`buzzer-activity-core`（SpecKit 002＋004）、`sheets-writeback-csv-export`（SpecKit 005）、`activity-extras`（SpecKit 004 的加強功能）都建立在本 change 的使用者、角色與組別之上，完整對照見 `design.md` D1；後續 change 直接填入本 change 建立的「題目管理」與「搶答活動」畫面，選單項目不變。
