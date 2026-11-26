"""老師畫面與學生畫面的資料（design D7、D9）。

樣板只從這裡產生的 dict 取值。dict 只含可序列化的值、不含「目前時間」，
因此可以直接雜湊成輪詢的 `version`：畫面所需的資料沒變時版本相同，前端就不替換畫面。

資訊隔離（student-buzzer「作答中的資訊隔離」）：`student_view` 在作答中只查詢本組的送出；
只有目前題目已結束後才查詢該輪全部送出，而且只帶順位、組名與答案，不帶送出時間與送出者。
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

from django.urls import reverse

from accounts.models import User

from . import presence, recovery, services
from .countdown import to_ms
from .models import Activity, ActivityQuestion, QuestionRound

Phase = Activity.Phase
Status = ActivityQuestion.Status

LONG_ANSWER_LINES = 6

CLOSE_CONFIRM = "確定要結束{title}的搶答嗎？結束後各組無法再送出。"
END_ANSWERING = "目前題目作答中，結束活動會先結束本題並保留已送出的答案。"
END_NOT_OPENED = "尚有 {count} 題未開放，結束後無法再開放本場題目。"
END_CONFIRM = "確定結束活動？"
NEW_ACTIVITY_CONFIRM = "確定要開始新活動嗎？上一場的結果會保留，但不再顯示於新活動。"
REOPEN_CONFIRM = "重新開放會取代{title}目前的結果（{current}），確定重新開放？"


def version_of(view: dict) -> str:
    raw = json.dumps(view, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def elapsed_text(opened_at, received_at) -> str:
    """送出時間「開放後 x.x 秒」：四捨五入到 0.1 秒（SpecKit 004 R9）。"""
    micro = (received_at - opened_at) // timedelta(microseconds=1)
    tenths = (max(0, micro) + 50_000) // 100_000
    return f"{tenths // 10}.{tenths % 10}"


def answer_item(part_label, answer: str, key: str) -> dict:
    lines = answer.split("\n")
    item = {"part_label": part_label, "answer": answer, "key": key}
    if len(lines) > LONG_ANSWER_LINES:
        item["preview"] = "\n".join(lines[:LONG_ANSWER_LINES])
    return item


def _answers(submission, parts_by_index, is_group: bool) -> list[dict]:
    return [
        answer_item(
            parts_by_index.get(p.part_index) if is_group else None,
            p.answer,
            f"s{submission.pk}-p{p.part_index}",
        )
        for p in submission.parts.all()
    ]


def question_item(question: ActivityQuestion) -> dict:
    """完整題目：題號、單題或題組、共同題幹與各小題的題目文字。"""
    return {
        "id": question.pk,
        "title": services.question_title(question),
        "is_group": question.is_group,
        "stem_text": question.stem_text,
        "parts": [
            {"index": p.part_index, "part_label": p.part_label, "text": p.question_text}
            for p in question.parts.all()
        ],
    }


# ---------------------------------------------------------------- 學生


def student_view(student) -> dict:
    group = User.objects.filter(pk=student.pk).values_list("group_number", flat=True).first()
    view = {"group": group, "group_label": services.group_name(group) if group else "尚未分組"}
    activity = services.latest_activity()
    if activity is None:
        view["state"] = "NO_ACTIVITY"
        return view
    if activity.phase == Phase.ENDED:
        view["state"] = "ENDED"
        return view
    if group is None:
        view["state"] = "UNGROUPED"
        return view
    if activity.phase == Phase.WAITING:
        view["state"] = "WAITING"
        return view

    question = activity.current_question
    view["question"] = question_item(question)
    parts_by_index = {p.part_index: p.part_label for p in question.parts.all()}
    if activity.phase == Phase.ANSWERING:
        rnd = services.current_round(question)
        own = rnd.submissions.filter(group_number=group).prefetch_related("parts").first()
        view.update(
            state="ANSWERING",
            round=rnd.number,
            ends_at_ms=to_ms(rnd.ends_at),
            own=_answers(own, parts_by_index, question.is_group) if own else None,
        )
        return view

    # 已結束：揭曉順位、組名與答案（不含送出時間與送出者）
    result = services.question_result(question)
    rows = [
        {
            "rank": sub.rank,
            "group_name": services.group_name(sub.group_number),
            "is_own": sub.group_number == group,
            "answers": _answers(sub, parts_by_index, question.is_group),
        }
        for sub in result.submissions
    ]
    own_rank = next((row["rank"] for row in rows if row["is_own"]), None)
    view.update(
        state="CLOSED",
        rows=rows,
        own_status="WON" if own_rank == 1 else ("LOST" if own_rank else "NONE"),
    )
    return view


# ---------------------------------------------------------------- 老師


def _presence(number: int, online: dict, members: dict) -> dict:
    """組別列的在線人數：在線 x／y（y 為該組目前人數）；x 為 0 時畫面顯示「離線」（activity-extras design D7）。"""
    return {"online": online.get(number, 0), "members": members.get(number, 0)}


def _start_panel(previous: Activity | None, online: dict) -> dict:
    req = services.start_requirements()
    links = {
        services.NO_QUESTION_SET: ("前往題目管理", reverse("teacher_questions")),
        services.NO_GROUPS: ("前往組別管理", reverse("student_manage")),
    }
    return {
        "question_set": (
            {
                "title": f"{req.question_set.spreadsheet_title}／{req.question_set.sheet_title}",
                "count": req.question_count,
            }
            if req.question_set and req.question_count
            else None
        ),
        "groups": [{"name": services.group_name(n), "count": c, "online": online.get(n, 0)} for n, c in req.groups],
        "problems": [
            {"message": p.message, "hint": p.hint, "link_label": links[p][0], "link_url": links[p][1]}
            for p in req.problems
        ],
        "can_start": not req.problems,
        "button_label": "開始新活動" if previous else "開始活動",
        "confirm": NEW_ACTIVITY_CONFIRM if previous else "",
    }


def _status_text(question, winners) -> str:
    if question.status == Status.NOT_OPENED:
        return "未開放"
    if question.status == Status.ANSWERING:
        return "作答中"
    winner = winners.get(question.pk)
    return f"已結束・{services.group_name(winner)}搶答成功" if winner else "已結束・無人送出"


def _summary(activity: Activity) -> dict:
    questions = list(activity.questions.all())
    winners = services.winners_by_question(activity)
    rows = []
    for q in questions:
        if q.status == Status.CLOSED:
            winner = winners.get(q.pk)
            text = f"{services.group_name(winner)}搶答成功" if winner else "無人送出"
        else:
            text = "未開放"
        rows.append({"id": q.pk, "title": services.question_title(q), "is_group": q.is_group, "text": text,
                     "viewable": q.status == Status.CLOSED})
    done = sum(1 for q in questions if q.status == Status.CLOSED)
    return {"total": len(questions), "done": done, "rows": rows}


def _submission_rows(rnd: QuestionRound, question: ActivityQuestion, presence_info=None) -> dict:
    """各組列。presence_info 為 (在線, 人數) 時每列附帶在線人數；None 時不帶（結果對話框）。"""
    parts_by_index = {p.part_index: p.part_label for p in question.parts.all()}
    submissions = list(rnd.submissions.select_related("student").prefetch_related("parts").order_by("rank"))
    submitted = {s.group_number for s in submissions}

    def presence_of(number):
        return _presence(number, *presence_info) if presence_info is not None else None

    rows = [
        {
            "rank": s.rank,
            "group_name": services.group_name(s.group_number),
            "elapsed": elapsed_text(rnd.opened_at, s.received_at),
            "student_name": s.student.display_name,
            "answers": _answers(s, parts_by_index, question.is_group),
            "presence": presence_of(s.group_number),
        }
        for s in submissions
    ]
    participants = list(rnd.participants.all())
    unsent = [
        {"group_name": services.group_name(p.group_number), "presence": presence_of(p.group_number)}
        for p in participants
        if p.group_number not in submitted
    ]
    return {"rows": rows, "unsent": unsent, "submitted": len(submissions), "total": len(participants)}


def result_board(question: ActivityQuestion, presence_info=None) -> dict | None:
    result = services.question_result(question)
    if result is None:
        return None
    board = _submission_rows(result.round, question, presence_info)
    board.update(
        question_id=question.pk,
        title=f"{services.question_title(question)}結果",
        reason=result.round.reason_label,
        empty=not board["rows"],
    )
    return board


def reopen_form(question: ActivityQuestion) -> dict | None:
    """結果對話框中的重新開放表單：只在活動等待開放或已結束、且題目已結束時提供（activity-extras design D2）。"""
    activity = question.activity
    if activity.phase not in (Phase.WAITING, Phase.CLOSED) or question.status != Status.CLOSED:
        return None
    winner = services.winner_of(question)
    current = f"{services.group_name(winner)}搶答成功" if winner else "無人送出"
    return {
        "question_id": question.pk,
        "confirm": REOPEN_CONFIRM.format(title=services.question_title(question), current=current),
    }


def _monitor(question: ActivityQuestion, presence_info) -> dict:
    rnd = services.current_round(question)
    board = _submission_rows(rnd, question, presence_info)
    board.update(
        question=question_item(question),
        ends_at_ms=to_ms(rnd.ends_at),
        all_submitted=board["total"] > 0 and board["submitted"] == board["total"],
        close_confirm=CLOSE_CONFIRM.format(title=services.question_title(question)),
    )
    return board


def teacher_view(selected=None) -> dict:
    activity = services.latest_activity()
    # 各組在線人數只放在老師畫面（activity-monitor「各組在線人數」；activity-extras design D6、D7）
    online = presence.online_by_group()
    if activity is None or activity.phase == Phase.ENDED:
        view = {"state": "IDLE", "start": _start_panel(activity, online)}
        if activity is not None:
            view["summary"] = _summary(activity)
        return view

    questions = list(activity.questions.prefetch_related("parts"))
    winners = services.winners_by_question(activity)
    not_opened = [q for q in questions if q.status == Status.NOT_OPENED]
    view = {
        "state": activity.phase,
        "phase_label": activity.phase_label,
        "done": sum(1 for q in questions if q.status == Status.CLOSED),
        "total": len(questions),
        # 伺服器重新啟動取消作答的提示，老師下一次操作後消失（activity-extras design D5）
        "notice": recovery.restart_notice(activity),
    }

    chosen = None
    if activity.phase in (Phase.WAITING, Phase.CLOSED):
        chosen = next((q for q in not_opened if str(q.pk) == str(selected)), None)
        chosen = chosen or services.next_question(activity, questions)
        view["open_form"] = question_item(chosen) if chosen else None
        view["all_done"] = not not_opened
    presence_info = (online, dict(services.groups_with_members()))
    if activity.phase == Phase.ANSWERING:
        view["monitor"] = _monitor(activity.current_question, presence_info)
    if activity.phase == Phase.CLOSED:
        view["result"] = result_board(activity.current_question, presence_info)

    view["questions"] = [
        {
            "id": q.pk,
            "title": services.question_title(q),
            "is_group": q.is_group,
            "status": q.status,
            "status_text": _status_text(q, winners),
            "selectable": chosen is not None and q.status == Status.NOT_OPENED,
            "selected": chosen is not None and q.pk == chosen.pk,
            "viewable": q.status == Status.CLOSED,
        }
        for q in questions
    ]
    confirm = []
    if activity.phase == Phase.ANSWERING:
        confirm.append(END_ANSWERING)
    if not_opened:
        confirm.append(END_NOT_OPENED.format(count=len(not_opened)))
    confirm.append(END_CONFIRM)
    view["end_confirm"] = "".join(confirm)
    return view
