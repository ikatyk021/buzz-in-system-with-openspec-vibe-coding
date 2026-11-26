"""題目集鎖定（change 2 design D14；buzzer-activity-core design D11）。

SpecKit 004 FR-005：搶答活動未結束時（等待開放、作答中、已結束），題目集不可確認匯入、重新匯入或清除，
並以「搶答活動進行中，無法變更題目集；請先結束活動」拒絕。`questions.services` 在這三個操作的開頭，
以及取代、清除題目集的資料庫交易內呼叫這個函式；讀取學習單與編輯標註草稿不受限制。
"""

from core.errors import UserError


def question_set_lock_error() -> UserError | None:
    """題目集目前不可變更時回傳原因與修正方式；可以變更時回傳 None。"""
    # 在函式內 import，questions 不在模組層級依賴 activities（buzzer-activity-core design D1）
    from activities.services import QUESTION_SET_LOCKED, question_set_locked

    return QUESTION_SET_LOCKED if question_set_locked() else None
