"""寫回與匯出的錯誤訊息（answer-writeback、result-export spec；design D7）。

文字與 SpecKit 005 的 `errors.ts`、`writebackService.ts` 相同（「此功能僅限老師使用」除外）。所有訊息都是固定
文字，不含 Google 的錯誤原文、權杖或內部細節。
"""

from __future__ import annotations

from core.errors import UserError, UserErrorException
from google_sheets.errors import SheetsError

# code: (HTTP 狀態, 訊息, 修正方式)
TEXT = {
    "NO_ACTIVITY_RESULTS": (404, "尚無搶答活動結果可寫回或匯出", "請先開始活動並完成至少一題"),
    "NOTHING_TO_WRITE": (409, "本場活動沒有搶答成功的答案可寫回", "可先匯出 CSV 保存結果"),
    "NOT_THIS_SHEET": (409, "這份學習單上找不到本場活動的作答格標註", "請確認是否為本場活動使用的學習單"),
    "PREVIEW_EXPIRED": (410, "預覽已失效", "請重新預覽"),
    "STALE": (409, "學習單在預覽後有變動，請重新預覽", "請重新預覽"),
    "IN_PROGRESS": (409, "寫回進行中，請稍候", "完成後會顯示寫回結果"),
    "OVERWRITE_REQUIRED": (
        400,
        "有作答格已有內容，請選擇「全部覆蓋」或「略過已有內容的格子」",
        "選擇覆蓋選項後再按「確認寫回」",
    ),
    "INVALID_MODE": (400, "覆蓋選項不正確", "請選擇「全部覆蓋」或「略過已有內容的格子」"),
    "INVALID_FALLBACK": (400, "勾選的「寫入匯入時的位置」不正確", "請重新預覽後再勾選"),
    "SHEET_PROTECTED_RANGE": (
        403,
        "作答格位於受保護範圍，無法寫入",
        "請擁有者解除保護或將你加入可編輯名單；試算表未被修改",
    ),
}

GOOGLE_LINK_CODES = {"GOOGLE_NOT_CONNECTED", "GOOGLE_AUTH_EXPIRED"}


class WritebackError(UserErrorException):
    """寫回或匯出的錯誤；`code` 供程式判斷，畫面依旗標提供動作（design D7）。

    - google_link：「前往連結 Google 帳號」
    - sheet_link：(試算表名稱／分頁名稱, 連結)
    - retry_preview：「重新預覽」
    - keep_preview：錯誤顯示在預覽上方，預覽保留可重試
    """

    def __init__(
        self,
        code: str,
        *,
        message: str | None = None,
        hint: str | None = None,
        status: int | None = None,
        google_link: bool = False,
        sheet_link: tuple[str, str] | None = None,
        retry_preview: bool = False,
        keep_preview: bool = False,
        details=None,
    ):
        default_status, default_message, default_hint = TEXT.get(code, (status or 400, message or "", hint or ""))
        super().__init__(
            UserError(message or default_message, default_hint if hint is None else hint),
            status=status or default_status,
            details=details,
        )
        self.code = code
        self.google_link = google_link
        self.sheet_link = sheet_link
        self.retry_preview = retry_preview
        self.keep_preview = keep_preview


def from_sheets_error(err: SheetsError, *, spreadsheet_title: str, sheet_title: str, confirming: bool) -> WritebackError:
    """把 change 2 的 Google 錯誤改寫成寫回情境的文字（answer-writeback「寫回時的…錯誤」）。"""
    rewrite = {
        "GOOGLE_NOT_CONNECTED": ("請先連結 Google 帳號", "請到「題目管理」按「連結 Google 帳號」"),
        "GOOGLE_AUTH_EXPIRED": ("Google 帳號授權已失效，請重新連結 Google 帳號", "請到「題目管理」重新連結"),
        "SHEET_NOT_FOUND": (
            "找不到這份試算表，可能已被刪除或移除共用",
            f"請確認「{spreadsheet_title}」仍存在並分享給你連結的 Google 帳號",
        ),
        "SHEET_TAB_NOT_FOUND": (
            f"找不到學習單分頁「{sheet_title}」，請確認分頁是否被刪除",
            "分頁被刪除時無法寫回，可改用「匯出結果 CSV」",
        ),
        "SHEET_NO_EDIT_PERMISSION": (
            "你連結的 Google 帳號沒有這份試算表的編輯權限",
            "請試算表擁有者將你設為編輯者；試算表未被修改",
        ),
        "GOOGLE_UNAVAILABLE": ("暫時無法連線到 Google 試算表，請稍後再試", "可稍後再按「確認寫回」重試"),
        "GOOGLE_RATE_LIMITED": ("暫時無法連線到 Google 試算表，請稍後再試", "Google 使用量暫時超過上限，請稍後重試"),
    }
    message, hint = rewrite.get(err.code, (err.error.message, err.error.hint))
    return WritebackError(
        err.code,
        message=message,
        hint=hint,
        status=err.status,
        google_link=err.code in GOOGLE_LINK_CODES,
        keep_preview=confirming,
    )
