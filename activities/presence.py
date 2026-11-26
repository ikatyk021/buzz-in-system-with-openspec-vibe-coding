"""各組在線人數（activity-monitor「各組在線人數」；activity-extras design D6）。

學生搶答頁（首次載入與每 0.5 秒的輪詢）向伺服器取得狀態時呼叫 `touch()`，在記憶體中記下該學生最後一次
請求的時間；最近 5 秒內有請求就算在線。不寫入資料庫，輪詢維持唯讀（buzzer-activity-core design D10）。

- `runserver` 是單一行程多執行緒，執行緒共享這個字典；重新啟動後字典為空，學生下一次輪詢就恢復。
- 以學生 id 為鍵：同一學生多個分頁或裝置只算 1 人；計數時依學生「目前」的組別，未分組不計入。
- 只有老師畫面讀取在線人數，學生畫面不含任何在線資料。
"""

from __future__ import annotations

import threading
from datetime import timedelta

from accounts.models import User

from . import clock

ONLINE_SECONDS = 5
_WINDOW = timedelta(seconds=ONLINE_SECONDS)

_lock = threading.Lock()
_last_seen: dict = {}  # 學生 id → 最後一次請求的時間


def touch(student) -> None:
    with _lock:
        _last_seen[student.pk] = clock.now()


def online_student_ids() -> set[int]:
    """最近 5 秒內有請求的學生 id；同時清掉過期的項目。"""
    now = clock.now()
    with _lock:
        for student_id, seen in list(_last_seen.items()):
            if not timedelta(0) <= now - seen < _WINDOW:
                del _last_seen[student_id]
        return set(_last_seen)


def online_by_group() -> dict[int, int]:
    """{組號: 在線人數}，依學生目前所屬的組別計算。"""
    ids = online_student_ids()
    if not ids:
        return {}
    counts: dict[int, int] = {}
    for number in User.objects.students().filter(pk__in=ids, group_number__isnull=False).values_list(
        "group_number", flat=True
    ):
        counts[number] = counts.get(number, 0) + 1
    return counts


def reset() -> None:
    """清除所有在線紀錄（測試用）。"""
    with _lock:
        _last_seen.clear()
