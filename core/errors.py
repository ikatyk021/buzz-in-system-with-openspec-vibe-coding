"""一致的錯誤訊息格式（app-foundation spec「一致的錯誤訊息格式」、design D10）。

每個錯誤都有「原因」（message）與「如何修正」（hint）；欄位錯誤由樣板在前面加上欄位名稱，
所以畫面上同時看得到「哪個欄位或操作、為什麼錯、怎麼修正」。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class UserError:
    message: str
    hint: str = ""


class UserErrorException(Exception):
    """服務層回報可預期的錯誤，由 view 轉成畫面上的錯誤訊息。"""

    def __init__(self, error: UserError, status: int = 400, field: str | None = None, details=None):
        super().__init__(error.message)
        self.error = error
        self.status = status
        self.field = field
        self.details = details
