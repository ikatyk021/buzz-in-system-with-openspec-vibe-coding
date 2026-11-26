"""作答倒數的規則（answer-countdown spec、design D12；SpecKit 007 contracts/ui-countdown.md）。

伺服器首次產生頁面時以這裡的規則算出倒數文字與顏色狀態；`static/js/live-sync.js` 以同一套規則
（同樣的門檻、無條件進位與格式）在瀏覽器中每 250 ms 更新。兩邊調整時必須一起修改。
"""

import math
from datetime import timedelta

URGENT_SEC = 10  # 剩餘秒數（無條件進位後）≤ 10 時改為橘色

NORMAL = "normal"
URGENT = "urgent"
EXPIRED = "expired"

STUDENT_EXPIRED_TEXT = "時間到，等待結果"
TEACHER_EXPIRED_TEXT = "時間到，結算中"


def remaining_seconds(remaining_ms: float) -> int:
    """不足 1 秒的部分無條件進位：剩 10.4 秒顯示 11。"""
    return math.ceil(max(0, remaining_ms) / 1000)


def phase_for(remaining_ms: float) -> str:
    if remaining_ms <= 0:
        return EXPIRED
    if remaining_seconds(remaining_ms) <= URGENT_SEC:
        return URGENT
    return NORMAL


def format_mmss(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def to_ms(moment) -> int:
    return int(moment.timestamp() * 1000)


def countdown_state(ends_at, now, expired_text: str) -> dict:
    """倒數元件的初始呈現：`text`、`phase`（normal／urgent／expired）與結束時間點（毫秒）。"""
    remaining_ms = max(0.0, (ends_at - now) / timedelta(milliseconds=1))
    phase = phase_for(remaining_ms)
    text = expired_text if phase == EXPIRED else format_mmss(remaining_seconds(remaining_ms))
    return {"text": text, "phase": phase, "ends_at_ms": to_ms(ends_at), "expired_text": expired_text}
