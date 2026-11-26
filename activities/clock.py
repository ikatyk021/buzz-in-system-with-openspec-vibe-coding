"""活動使用的時間來源（design D14）。

服務層、畫面資料與倒數一律呼叫 `now()`，測試以 `unittest.mock.patch("activities.clock.now")` 控制時間。
"""

from django.utils import timezone


def now():
    return timezone.now()
