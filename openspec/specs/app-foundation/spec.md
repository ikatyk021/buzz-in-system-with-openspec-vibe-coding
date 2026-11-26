# app-foundation Specification

## Purpose

定義整個系統共用的基礎行為：啟動時的設定檢查、機敏資料只來自環境變數且不外洩、一致的錯誤訊息格式，以及與 SpecKit 組相同的米白／撞色 UI 風格與 RWD 版面規範。

## Requirements

### Requirement: 啟動時檢查必要設定

系統 MUST 在啟動時檢查所有必要設定是否存在且格式正確；任一項缺少或不符規則時 MUST 拒絕啟動，並列出出錯的設定名稱與規則，MUST NOT 顯示任何設定值。必要設定與規則：`DJANGO_SECRET_KEY` 至少 32 字元、`STUDENT_DEFAULT_PASSWORD` 4–64 字元、`TEACHER_INITIAL_PASSWORD` 8–64 字元。選填設定若有填寫也 MUST 檢查：`TEACHER_ACCOUNT` 為 4–20 個英文字母或數字（預設 `teacher`）、`SESSION_IDLE_MINUTES` 為 5–1440 的整數（預設 120）。

#### Scenario: 缺少必要設定

- **GIVEN** 環境變數中沒有 `STUDENT_DEFAULT_PASSWORD`
- **WHEN** 啟動系統
- **THEN** 系統拒絕啟動，訊息指出缺少 `STUDENT_DEFAULT_PASSWORD`，且不顯示任何設定值

#### Scenario: 設定格式不符

- **GIVEN** `TEACHER_INITIAL_PASSWORD` 只有 5 個字元
- **WHEN** 啟動系統
- **THEN** 系統拒絕啟動，訊息指出 `TEACHER_INITIAL_PASSWORD` 須為 8–64 字元，且不顯示該值

#### Scenario: 選填設定未填時使用預設值

- **GIVEN** 必要設定皆正確，`TEACHER_ACCOUNT` 與 `SESSION_IDLE_MINUTES` 未設定
- **WHEN** 啟動系統
- **THEN** 系統正常啟動，老師帳號名稱為 `teacher`，閒置逾時為 120 分鐘

### Requirement: 機敏資料只來自環境變數且不外洩

密碼、金鑰等機敏資料 MUST 只來自環境變數（本機以 `.env` 檔提供，且該檔 MUST 列入 `.gitignore`）；repo MUST 只提供不含任何實際值的 `.env.example`。系統的任何畫面、錯誤訊息與紀錄 MUST NOT 出現明文密碼、系統金鑰（含 Google 用戶端密鑰與權杖加密金鑰），或老師的 Google 授權權杖與授權碼。

#### Scenario: repo 不含機敏值

- **WHEN** 檢查 repo 的所有檔案
- **THEN** 找不到 `.env` 檔，`.env.example` 中每個欄位都沒有值，原始碼與文件中沒有任何實際密碼或金鑰

#### Scenario: 錯誤與紀錄不含密碼

- **GIVEN** 使用者以錯誤密碼登入、或修改密碼時輸入不合規的新密碼
- **WHEN** 檢查回應畫面與系統紀錄
- **THEN** 其中都不包含使用者輸入的密碼或任何系統金鑰

#### Scenario: Google 串接的回應與紀錄不含授權資訊

- **GIVEN** 老師完成 Google 帳號連結、讀取學習單、確認匯入，並發生一次授權失效與一次 Google 錯誤
- **WHEN** 檢查這些操作的回應畫面、Google 導回後系統再導向的網址，以及系統紀錄（含伺服器的請求紀錄）
- **THEN** 其中都不包含 Google 用戶端密鑰、權杖加密金鑰、授權權杖或授權碼

### Requirement: 一致的錯誤訊息格式

所有錯誤訊息 MUST 以一致的樣式呈現，內容包含：出錯的欄位或操作、原因、使用者可以如何修正。錯誤訊息 MUST NOT 包含內部技術細節（例如堆疊追蹤、SQL、檔案路徑）。

#### Scenario: 表單欄位錯誤

- **WHEN** 使用者送出含錯誤欄位的表單
- **THEN** 畫面以統一的錯誤樣式指出是哪個欄位、為什麼錯、應如何修正，並保留使用者其他已輸入的內容（密碼欄除外）

#### Scenario: 非預期的伺服器錯誤

- **GIVEN** 系統以非除錯模式執行
- **WHEN** 處理請求時發生非預期錯誤
- **THEN** 使用者看到一般性的錯誤說明與可採取的動作，畫面不出現堆疊追蹤或內部細節

### Requirement: 統一的 UI 風格

所有頁面 MUST 使用同一套視覺規範，且色票 MUST 與 SpecKit 組相同：頁面底色米白 `#FAF7F0`、區塊底色 `#F5F0E6`、主要按鈕深藍 `#1F3A93`、強調按鈕珊瑚橘 `#FF6B4A`、危險色 `#B42318`、文字 `#2B2A27`；字體與錯誤訊息樣式全站一致。破壞性操作的按鈕 MUST 與一般操作有明顯區別。

#### Scenario: 頁面套用共用風格

- **WHEN** 使用者開啟登入頁、學生管理頁或學生首頁
- **THEN** 背景為米白色系，主要操作按鈕使用與背景明顯對比的撞色，錯誤訊息樣式相同

### Requirement: 跨裝置可用的 RWD 版面

所有頁面 MUST 採 mobile-first 版面，在 320px 至 1920px 寬度之間皆可完整操作且不出現水平捲動；所有可點擊元件的觸控區域 MUST 至少 44×44 px。

#### Scenario: 手機寬度

- **GIVEN** 螢幕寬度為 375px
- **WHEN** 使用者開啟任一頁面並完成該頁的所有操作
- **THEN** 頁面不需要左右捲動，所有按鈕與連結的觸控區域至少 44×44 px

#### Scenario: 桌機寬度

- **GIVEN** 螢幕寬度為 1440px
- **WHEN** 使用者開啟任一頁面
- **THEN** 內容完整呈現且不出現水平捲動

### Requirement: Google 串接設定的檢查

Google 試算表串接的三個設定為**成組的選填設定**，系統 MUST 在啟動時與其他設定一起檢查：`GOOGLE_CLIENT_ID`（1–200 字元，以 `.apps.googleusercontent.com` 結尾）、`GOOGLE_CLIENT_SECRET`（1–200 字元）、`GOOGLE_TOKEN_ENCRYPTION_KEY`（base64 編碼，解碼後恰好 32 bytes）。三者全部留空時視為未設定 Google 串接，系統 MUST 正常啟動；只填部分、或任一項格式不符時，MUST 拒絕啟動並列出出錯的設定名稱與規則，MUST NOT 顯示任何設定值。

#### Scenario: Google 串接設定全部留空

- **GIVEN** 必要設定皆正確，`GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_TOKEN_ENCRYPTION_KEY` 都未設定
- **WHEN** 啟動系統
- **THEN** 系統正常啟動，Google 串接視為未設定

#### Scenario: Google 串接設定只填部分

- **GIVEN** 必要設定皆正確，只設定了 `GOOGLE_CLIENT_ID` 與 `GOOGLE_CLIENT_SECRET`
- **WHEN** 啟動系統
- **THEN** 系統拒絕啟動，訊息指出缺少 `GOOGLE_TOKEN_ENCRYPTION_KEY` 及其規則，且不顯示任何設定值

#### Scenario: 加密金鑰長度不符

- **GIVEN** 三個 Google 設定都有填，但 `GOOGLE_TOKEN_ENCRYPTION_KEY` 解碼後只有 16 bytes
- **WHEN** 啟動系統
- **THEN** 系統拒絕啟動，訊息指出 `GOOGLE_TOKEN_ENCRYPTION_KEY` 須為 base64 編碼、解碼後恰好 32 bytes，且不顯示該值
