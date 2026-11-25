"""題目匯入流程的錯誤訊息（question-import spec；文字與 SpecKit ERROR_TEXT 相同）。"""

from core.errors import UserError, UserErrorException

ERROR_TEXT = {
    "DRAFT_NOT_FOUND": (404, "找不到這份標註草稿", "請重新讀取學習單"),
    "DRAFT_EXPIRED": (410, "標註進度已超過 30 分鐘未儲存而失效", "請重新讀取學習單"),
    "DRAFT_REVISION_CONFLICT": (409, "此學習單已在其他視窗修改", "請重新載入以取得最新的標註"),
    "ANNOTATION_FORMAT": (400, "標註格式不正確", "請重新載入頁面後再試"),
    "ANNOTATION_INVALID": (422, "標註尚未完成或有錯誤", "請依清單逐項修正後再預覽"),
    "SHEET_CHANGED": (409, "學習單在標註期間被修改", "請重新讀取並確認標註"),
    "IMPORT_IN_PROGRESS": (409, "匯入進行中，請稍候", "請稍候再重新整理頁面"),
    "NO_QUESTION_SET": (404, "目前沒有題目集可重新匯入", "請貼上學習單連結開始匯入"),
}


class QuestionError(UserErrorException):
    def __init__(self, code: str, *, message: str | None = None, details=None):
        status, default_message, hint = ERROR_TEXT[code]
        super().__init__(UserError(message or default_message, hint), status=status, details=details)
        self.code = code
