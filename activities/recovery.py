"""伺服器重新啟動後的恢復（activity-control「伺服器在作答中重新啟動」「重新啟動取消作答的老師提示」；
activity-extras design D4、D5）。

- `recover_after_restart()` 由自訂的 `runserver` 指令在伺服器行程開始接受請求之前呼叫一次。
  作答中的題目（含已過結束時間但尚未結算者，不先到期結算）一律取消：刪除該輪與其送出（SpecKit 002
  SC-008「作答中題目的送出 0 筆殘留」），題目恢復為重新開放前的有效結果或未開放，活動回到等待開放。
- 老師提示不另存欄位：活動的最後一筆事件是「重新啟動取消作答」時才顯示。老師之後任何會改變狀態的操作
  都會寫入新事件，提示就自然消失（與 SpecKit「下一次操作後清除」相同）。
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction

from . import clock
from .models import Activity, ActivityEvent, ActivityQuestion
from .services import _event, question_title, valid_closed_round

Phase = Activity.Phase
Status = ActivityQuestion.Status

CANCELLED = "CANCELLED"  # 第一次開放（或之前沒有有效結果）的題目：回到未開放
RESTORED = "RESTORED"  # 重新開放的題目：恢復原本的有效結果

NOTICES = {
    CANCELLED: "伺服器重新啟動，{title}作答已取消，可重新開放",
    RESTORED: "伺服器重新啟動，{title}重新作答已取消，保留原結果",
}


@dataclass
class Recovery:
    question: ActivityQuestion
    kind: str

    @property
    def notice(self) -> str:
        return NOTICES[self.kind].format(title=question_title(self.question))


def recover_after_restart() -> Recovery | None:
    """取消作答中的題目；沒有作答中的題目時不改任何資料並回傳 None。"""
    with transaction.atomic():
        activity = Activity.objects.filter(is_open=True, phase=Phase.ANSWERING).first()
        if activity is None or activity.current_question_id is None:
            return None
        question = ActivityQuestion.objects.get(pk=activity.current_question_id)
        # 刪除本輪（連帶刪除送出、各小題答案與參與組別）；下一次開放重新使用同一個輪次編號
        question.rounds.filter(number=question.current_round, closed_at__isnull=True).delete()
        question.current_round = max(0, question.current_round - 1)
        # 舊輪要到新一輪結束時才作廢，所以重新開放的題目此時仍有未作廢的已結束輪次
        kind = RESTORED if valid_closed_round(question) is not None else CANCELLED
        question.status = Status.CLOSED if kind == RESTORED else Status.NOT_OPENED
        question.save(update_fields=["current_round", "status"])
        activity.phase = Phase.WAITING
        activity.current_question = None
        activity.save(update_fields=["phase", "current_question"])
        _event(activity, ActivityEvent.Type.RESTART_CANCELLED, at=clock.now(), question=question, detail=kind)
    return Recovery(question, kind)


def restart_notice(activity: Activity) -> str:
    """老師畫面的重新啟動提示；最後一筆事件不是「重新啟動取消作答」時為空字串。"""
    last = activity.events.select_related("question").order_by("-id").first()
    if last is None or last.type != ActivityEvent.Type.RESTART_CANCELLED or last.question is None:
        return ""
    return Recovery(last.question, last.detail if last.detail in NOTICES else CANCELLED).notice
