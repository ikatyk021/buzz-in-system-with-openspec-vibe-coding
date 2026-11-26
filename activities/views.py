"""搶答活動的頁面、輪詢端點與操作端點（design D8～D10）。

- 頁面（GET）：首次載入就以伺服器端產生的完整 HTML 呈現目前狀態與倒數。
- 輪詢（GET，`poll_endpoint`）：回傳 `version`、`server_now` 與區塊 HTML；前端帶上目前的版本 `v`，
  版本相同時省略 HTML。輪詢不儲存 session，不延長閒置時間。
- 操作（POST，fetch）：回傳 JSON；錯誤一律是「原因＋修正方式」。
"""

from datetime import datetime
from datetime import timezone as dt_timezone

from django.http import JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET, require_POST

from core.errors import UserErrorException
from core.permissions import STUDENT, TEACHER, poll_endpoint, student_required, teacher_required

from . import clock, presence, services
from .countdown import STUDENT_EXPIRED_TEXT, TEACHER_EXPIRED_TEXT, countdown_state, to_ms
from .models import ActivityQuestion
from .views_model import reopen_form, result_board, student_view, teacher_view, version_of

MAX_ANSWER_FIELDS = 50


def _json_error(exc: UserErrorException) -> JsonResponse:
    details = exc.details
    if isinstance(details, list):
        details = [{"message": e.message, "hint": e.hint} for e in details]
    payload = {"error": {"message": exc.error.message, "hint": exc.error.hint}}
    if exc.field:
        payload["field"] = exc.field
    if details is not None:
        payload["details"] = details
    return JsonResponse(payload, status=exc.status)


def _countdown(view: dict, expired_text: str):
    ends_at_ms = view.get("ends_at_ms") or (view.get("monitor") or {}).get("ends_at_ms")
    if ends_at_ms is None:
        return None
    ends_at = datetime.fromtimestamp(ends_at_ms / 1000, tz=dt_timezone.utc)
    return countdown_state(ends_at, clock.now(), expired_text)


def _context(view: dict, expired_text: str, **extra) -> dict:
    return {"view": view, "countdown": _countdown(view, expired_text), "version": version_of(view), **extra}


def _state_response(request, view: dict, template: str, expired_text: str) -> JsonResponse:
    version = version_of(view)
    payload = {"version": version, "server_now": to_ms(clock.now())}
    if request.GET.get("v") != version:
        payload["html"] = render_to_string(template, _context(view, expired_text), request=request)
    return JsonResponse(payload)


# ---------------------------------------------------------------- 老師


@teacher_required
def teacher_activity(request):
    """老師主頁「搶答活動」（teacher-navigation、activity-control、activity-monitor spec）。"""
    services.close_if_due()
    view = teacher_view(request.GET.get("q"))
    context = _context(view, TEACHER_EXPIRED_TEXT, nav_current="activity", server_now=to_ms(clock.now()))
    return render(request, "activities/teacher.html", context)


@require_GET
@poll_endpoint(TEACHER)
def teacher_state(request):
    services.close_if_due()
    view = teacher_view(request.GET.get("q"))
    return _state_response(request, view, "activities/_teacher_region.html", TEACHER_EXPIRED_TEXT)


def _teacher_operation(request, operation):
    try:
        operation()
    except UserErrorException as exc:
        return _json_error(exc)
    return JsonResponse({"ok": True})


@require_POST
@poll_endpoint(TEACHER, poll=False)
def teacher_start(request):
    return _teacher_operation(request, lambda: services.start_activity(request.user))


@require_POST
@poll_endpoint(TEACHER, poll=False)
def teacher_open(request):
    return _teacher_operation(
        request,
        lambda: services.open_question(request.user, request.POST.get("question"), request.POST.get("seconds")),
    )


@require_POST
@poll_endpoint(TEACHER, poll=False)
def teacher_reopen(request):
    """重新開放已結束的題目（activity-control「重新開放已結束的題目」；activity-extras design D2）。"""
    return _teacher_operation(
        request,
        lambda: services.reopen_question(
            request.user, request.POST.get("question"), request.POST.get("seconds"), request.POST.get("confirm") == "1"
        ),
    )


@require_POST
@poll_endpoint(TEACHER, poll=False)
def teacher_close(request):
    return _teacher_operation(request, lambda: services.close_question(request.user, request.POST.get("question")))


@require_POST
@poll_endpoint(TEACHER, poll=False)
def teacher_back_to_waiting(request):
    return _teacher_operation(request, lambda: services.back_to_waiting(request.user))


@require_POST
@poll_endpoint(TEACHER, poll=False)
def teacher_end(request):
    return _teacher_operation(request, lambda: services.end_activity(request.user))


@require_GET
@poll_endpoint(TEACHER, poll=False)
def teacher_question_result(request, question_id):
    """已結束題目的結果看板（唯讀，對話框內容）。不改變任何狀態。"""
    activity = services.latest_activity()
    question = ActivityQuestion.objects.filter(pk=question_id, activity=activity).first() if activity else None
    board = result_board(question) if question else None
    if board is None:
        return JsonResponse(
            {"error": {"message": "這一題還沒有結果", "hint": "題目結束後才能查看結果"}}, status=404
        )
    # 等待開放或已結束時，結果下方附上重新開放表單（activity-extras design D2）；對話框不顯示在線人數（D7）
    html = render_to_string(
        "activities/_result_dialog.html",
        {"board": board, "in_dialog": True, "reopen": reopen_form(question)},
        request=request,
    )
    return JsonResponse({"html": html, "title": board["title"]})


# ---------------------------------------------------------------- 學生


@student_required
def student_buzzer(request):
    """學生搶答頁（student-buzzer spec）。"""
    presence.touch(request.user)  # 各組在線人數（activity-extras design D6）
    services.close_if_due()
    view = student_view(request.user)
    context = _context(view, STUDENT_EXPIRED_TEXT, server_now=to_ms(clock.now()))
    return render(request, "activities/student.html", context)


@require_GET
@poll_endpoint(STUDENT)
def student_state(request):
    presence.touch(request.user)
    services.close_if_due()
    view = student_view(request.user)
    return _state_response(request, view, "activities/_student_region.html", STUDENT_EXPIRED_TEXT)


@require_POST
@poll_endpoint(STUDENT, poll=False)
def student_submit(request):
    answers = []
    for index in range(MAX_ANSWER_FIELDS):
        key = f"answer_{index}"
        if key not in request.POST:
            break
        answers.append(request.POST[key])
    try:
        services.submit_answer(request.user, request.POST.get("question"), request.POST.get("round"), answers)
    except UserErrorException as exc:
        return _json_error(exc)
    # 送出成功只回報「本組已送出」，不透露順位（student-buzzer「作答中的資訊隔離」）
    return JsonResponse({"ok": True, "message": "本組已送出"})
