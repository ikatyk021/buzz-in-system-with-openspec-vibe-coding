"""題目集鎖定的呼叫點（design D14）。

SpecKit 004 FR-005：搶答活動未結束時，題目集不可重新匯入或清除，並以
「搶答活動進行中，無法變更題目集；請先結束活動」拒絕。這條規則屬於 buzzer-activity-core；
本 change 只在「確認匯入」「重新匯入」「清除題目集」的開頭呼叫這個函式，目前一律不鎖。
buzzer-activity-core 改寫這個函式即可，不必改動匯入流程。
"""

from core.errors import UserError


def question_set_lock_error() -> UserError | None:
    """題目集目前不可變更時回傳原因與修正方式；可以變更時回傳 None。"""
    return None
