"""題目管理畫面與其操作（teacher-navigation spec「題目管理畫面」、design D3、D9、D10）。

所有路由都只限老師使用；會改變資料的操作一律用 POST 並有 CSRF 保護（JSON 端點以 X-CSRFToken 標頭）。
成功後 Post/Redirect/Get 回題目管理；錯誤以「原因＋修正方式」顯示在對應的區塊。
"""

from __future__ import annotations

import json

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from core.errors import UserError, UserErrorException
from core.permissions import teacher_required
from google_sheets import services as google
from google_sheets.codec import MAX_PARTS, MAX_QUESTIONS

from . import annotation, services
from .errors import QuestionError
from .models import QuestionEvent

FLASH_KEY = "questions_flash"

CONNECT_RESULT_TEXT = {
    google.DENIED: UserError("未完成 Google 帳號連結，請再試一次", "請再按一次「連結 Google 帳號」"),
    google.SCOPE_MISSING: UserError(
        "需要同意存取 Google 試算表，才能匯入學習單", "請再按一次「連結 Google 帳號」，並勾選試算表的存取權限"
    ),
    google.STATE_INVALID: UserError("連結請求已失效，請重新按「連結 Google 帳號」", ""),
    google.CONNECT_ERROR: UserError("暫時無法完成 Google 帳號連結，請稍後再試", ""),
}
LOCALHOST_ONLY = UserError(
    "Google 帳號連結只能從 localhost 開啟", "請改用 http://localhost:8000 開啟題目管理後再連結"
)


# ---------------------------------------------------------------- 錯誤的暫存（PRG 後顯示在對應區塊）


def _flash(request, where: str, error: UserError, **extra):
    items = request.session.get(FLASH_KEY, [])
    items.append({"where": where, "message": error.message, "hint": error.hint, **extra})
    request.session[FLASH_KEY] = items


def _pop_flash(request) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for item in request.session.pop(FLASH_KEY, []):
        grouped.setdefault(item["where"], []).append(item)
    return grouped


def _home():
    return redirect("teacher_questions")


# ---------------------------------------------------------------- 頁面


def _draft_payload(request, draft) -> dict:
    snapshot = services.snapshot_of(draft)
    doc = draft.annotations_json
    return {
        "id": str(draft.id),
        "revision": draft.revision,
        "sheetTitle": draft.sheet_title,
        "grid": draft.snapshot_json,
        "annotations": doc,
        "validation": annotation.validate(doc, snapshot, complete=True),
        "saveUrl": reverse("question_draft_annotations", args=[draft.id]),
        "previewUrl": reverse("question_draft_preview", args=[draft.id]),
        "maxQuestions": MAX_QUESTIONS,
        "maxParts": MAX_PARTS,
    }


def _render_page(request, *, status=200, **extra):
    user = request.user
    services.purge_drafts()
    configured = google.is_configured()
    conn = google.connection_for(user) if configured else None
    draft = services.current_draft(user)
    qs = services.current_set()
    flashes = _pop_flash(request)

    sheet_choices = extra.pop("sheet_choices", None)
    selected_sheet_id = extra.pop("selected_sheet_id", None)
    if sheet_choices is None and draft is not None and len(draft.sheets_json) > 1:
        sheet_choices = draft.sheets_json
        selected_sheet_id = draft.sheet_id
    for item in flashes.get("import", []):
        if item.get("sheets"):
            sheet_choices = item["sheets"]
    link_value = extra.pop("link_value", None)
    if link_value is None:
        link_value = draft.source_url if draft is not None else ""
        for item in flashes.get("import", []):
            link_value = item.get("link", link_value)

    context = {
        "nav_current": "questions",
        "google_configured": configured,
        "connected": conn is not None,
        "google_email": conn.google_email if conn else "",
        "draft": draft,
        "draft_payload": _draft_payload(request, draft) if draft is not None else None,
        "question_set": qs,
        "question_set_items": services.question_set_view(qs) if qs else [],
        "link_value": link_value,
        "sheet_choices": sheet_choices,
        "selected_sheet_id": selected_sheet_id,
        "flash": flashes,
        **extra,
    }
    return render(request, "questions/manage.html", context, status=status)


@teacher_required
@require_GET
def teacher_questions(request):
    """「題目管理」（teacher-navigation spec「題目管理畫面」）。"""
    return _render_page(request)


# ---------------------------------------------------------------- Google 帳號連結（design D3）


def _is_localhost(request) -> bool:
    host = request.get_host()
    hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host
    return hostname == "localhost"


@teacher_required
@require_POST
def google_connect(request):
    if not _is_localhost(request):
        _flash(request, "google", LOCALHOST_ONLY)
        return _home()
    if not request.session.session_key:
        request.session.save()
    redirect_uri = request.build_absolute_uri(reverse("google_callback"))
    try:
        auth_url = google.GoogleAuthService().start(request.user, request.session.session_key, redirect_uri)
    except UserErrorException as exc:
        _flash(request, "google", exc.error)
        return _home()
    return redirect(auth_url)


@teacher_required
@require_GET
def google_callback(request):
    """Google 授權回呼（固定網址 /teacher/google/callback/）。處理後一律導回題目管理，網址不帶授權碼。"""
    result, email = google.GoogleAuthService().finish(
        request.user,
        request.session.session_key,
        state=request.GET.get("state", ""),
        code=request.GET.get("code", ""),
        error=request.GET.get("error", ""),
    )
    if result == google.CONNECTED:
        services.record_event(request.user, QuestionEvent.Type.GOOGLE_CONNECTED)
        messages.success(request, "已完成 Google 帳號連結")
    else:
        _flash(request, "google", CONNECT_RESULT_TEXT[result])
    return _home()


@teacher_required
@require_POST
def google_disconnect(request):
    if google.GoogleAuthService().disconnect(request.user):
        services.record_event(request.user, QuestionEvent.Type.GOOGLE_DISCONNECTED)
        messages.success(request, "已中斷 Google 連結")
    return _home()


# ---------------------------------------------------------------- 讀取學習單


def _parse_sheet_id(raw) -> int | None:
    if raw in (None, ""):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


@teacher_required
@require_POST
def read_sheet(request):
    """讀取學習單並建立標註草稿（question-import spec「讀取學習單並開始標註」）。"""
    link = request.POST.get("link", "")
    sheet_id = _parse_sheet_id(request.POST.get("sheet_id"))
    try:
        services.read_sheet_link(request.user, link, sheet_id)
    except UserErrorException as exc:
        sheets = (exc.details or {}).get("sheets") if isinstance(exc.details, dict) else None
        return _render_page(
            request,
            status=exc.status,
            import_error=exc.error,
            link_value=link,
            sheet_choices=[{"sheetId": s.sheet_id, "title": s.title} for s in sheets] if sheets else None,
            selected_sheet_id=None,
        )
    return _home()


# ---------------------------------------------------------------- 自動儲存標註（JSON，design D10）


def _json_error(exc: UserErrorException):
    body = {"error": {"code": getattr(exc, "code", "ERROR"), "message": exc.error.message, "hint": exc.error.hint}}
    if getattr(exc, "code", "") == "DRAFT_REVISION_CONFLICT":
        body["error"]["revision"] = exc.details["revision"]
    return JsonResponse(body, status=exc.status)


@teacher_required
@require_POST
def save_draft_annotations(request, draft_id):
    try:
        payload = json.loads(request.body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return _json_error(QuestionError("ANNOTATION_FORMAT"))
    try:
        result = services.save_annotations(request.user, draft_id, payload.get("revision"), payload.get("annotations"))
    except UserErrorException as exc:
        return _json_error(exc)
    return JsonResponse(result)


# ---------------------------------------------------------------- 預覽與確認匯入


@teacher_required
@require_GET
def draft_preview(request, draft_id):
    try:
        result = services.preview(request.user, draft_id)
    except QuestionError as exc:
        if exc.code == "ANNOTATION_INVALID":
            return _render_page(request, status=422, preview_error=exc.error, preview_issues=exc.details)
        _flash(request, "draft", exc.error)
        return _home()
    return _render_page(request, preview=result)


@teacher_required
@require_POST
def draft_confirm(request, draft_id):
    try:
        result = services.confirm(request.user, draft_id)
    except UserErrorException as exc:
        details = exc.details if getattr(exc, "code", "") == "ANNOTATION_INVALID" else None
        _flash(request, "draft", exc.error, **({"issues": details["issues"], "total": details["totalIssues"]} if details else {}))
        return _home()
    messages.success(request, f"已匯入 {result.question_set.question_count} 題")
    return _home()


# ---------------------------------------------------------------- 題目集


@teacher_required
@require_POST
def question_set_reimport(request):
    try:
        services.reimport(request.user)
    except UserErrorException as exc:
        _flash(request, "set", exc.error)
    return _home()


@teacher_required
@require_POST
def question_set_clear(request):
    try:
        if services.clear_question_set(request.user):
            messages.success(request, "已清除題目集")
    except UserErrorException as exc:
        _flash(request, "set", exc.error)
    return _home()
