"""Google 串接的錯誤訊息（google-sheets-integration spec「試算表存取錯誤的訊息」等、design D5）。

訊息與修正方式和 SpecKit `backend/src/lib/errors.ts` 的 ERROR_TEXT 相同。錯誤一律以固定文字呈現，
絕不帶出 Google 的錯誤原文、權杖或內部細節。
"""

from __future__ import annotations

import logging

from core.errors import UserError, UserErrorException

from .http import GoogleHttpError

logger = logging.getLogger("google_sheets")

# code: (HTTP 狀態, 訊息, 修正方式)
ERROR_TEXT = {
    "GOOGLE_NOT_CONFIGURED": (503, "系統尚未設定 Google 試算表串接", "請聯絡系統管理者"),
    "GOOGLE_NOT_CONNECTED": (409, "請先連結 Google 帳號，才能讀取學習單", "請按「連結 Google 帳號」"),
    "GOOGLE_AUTH_EXPIRED": (409, "Google 帳號授權已失效", "請重新連結 Google 帳號"),
    "GOOGLE_RATE_LIMITED": (
        503,
        "暫時無法連線到 Google 試算表",
        "Google 使用量暫時超過上限，請稍後再試",
    ),
    "GOOGLE_UNAVAILABLE": (503, "暫時無法連線到 Google 試算表", "請稍後再試"),
    "SHEET_LINK_INVALID": (
        400,
        "請貼上 Google 試算表連結",
        "例如 https://docs.google.com/spreadsheets/d/…",
    ),
    "SHEET_GID_INVALID": (
        400,
        "連結中的分頁編號（gid）格式不正確",
        "請重新從瀏覽器網址列複製試算表連結",
    ),
    "SHEET_NOT_FOUND": (404, "找不到這份試算表", "請確認連結是否正確"),
    "SHEET_FORBIDDEN": (
        403,
        "你連結的 Google 帳號沒有這份試算表的檢視權限",
        "請確認連結，或請擁有者將試算表分享給你",
    ),
    "SHEET_NO_EDIT_PERMISSION": (
        403,
        "你連結的 Google 帳號沒有這份試算表的編輯權限，無法保存標註",
        "請擁有者將你設為「編輯者」後再確認匯入",
    ),
    "SHEET_TAB_NOT_FOUND": (404, "找不到指定的分頁", "請從列出的分頁中選擇"),
    "SHEET_EMPTY": (422, "這個分頁是空的", "請選擇其他分頁"),
    "SHEET_TOO_LARGE": (
        422,
        "這個分頁的使用範圍超過上限 500 列 × 52 欄",
        "請把學習單放在範圍較小的分頁",
    ),
    "SHEET_NOT_NATIVE": (
        422,
        "這個檔案不是 Google 試算表格式（可能是上傳的 Excel 檔）",
        "請在 Google 試算表中選「檔案 → 儲存為 Google 試算表」，再貼上新檔案的連結",
    ),
    "CELL_REF_INVALID": (400, "儲存格位置格式不正確", "請使用 A1 表示法，例如 G7"),
}


class SheetsError(UserErrorException):
    """可預期的 Google 串接錯誤；`code` 供程式判斷，畫面只顯示 message 與 hint。"""

    def __init__(self, code: str, *, message: str | None = None, details=None):
        status, default_message, hint = ERROR_TEXT[code]
        super().__init__(UserError(message or default_message, hint), status=status, details=details)
        self.code = code


def map_google_error(err: Exception, phase: str) -> SheetsError:
    """把 Google 的 HTTP 錯誤轉成清楚的訊息（SpecKit research R2 的對應表）。

    `phase` 為 "read" 或 "write"：403 在讀取時是沒有檢視權限、寫入時是沒有編輯權限。
    紀錄只寫狀態碼與錯誤種類，不寫回應內容。
    """
    if isinstance(err, SheetsError):
        return err
    code = "GOOGLE_UNAVAILABLE"
    if isinstance(err, GoogleHttpError):
        if err.status == 401 or err.reason == "invalid_grant":
            code = "GOOGLE_AUTH_EXPIRED"
        elif err.status == 403:
            code = "SHEET_NO_EDIT_PERMISSION" if phase == "write" else "SHEET_FORBIDDEN"
        elif err.status == 404:
            code = "SHEET_NOT_FOUND"
        elif err.status == 429:
            code = "GOOGLE_RATE_LIMITED"
        elif err.status == 400 and err.reason == "FAILED_PRECONDITION":
            code = "SHEET_NOT_NATIVE"
        logger.warning("Google 請求失敗：status=%s reason=%s phase=%s", err.status, err.reason, phase)
    else:
        logger.error("Google 請求發生非預期錯誤：%s phase=%s", type(err).__name__, phase)
    return SheetsError(code)
