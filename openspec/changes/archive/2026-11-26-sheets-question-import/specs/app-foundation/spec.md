# Spec Delta：app-foundation

## ADDED Requirements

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

## MODIFIED Requirements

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
