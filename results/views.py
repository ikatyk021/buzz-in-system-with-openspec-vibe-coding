"""寫回與匯出的端點（design D11）。

三個端點都以 `poll_endpoint(TEACHER, poll=False)` 把關：學生得到 JSON 403「此功能僅限老師使用」、未登入得到
JSON 401（含登入頁網址），回應不含任何結果資料；照常儲存 session（屬於使用者操作）。
"""

import logging

from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET, require_POST

from activities import clock
from core.permissions import TEACHER, poll_endpoint

from . import csv_export, reader, writeback
from .errors import WritebackError
from .models import ExportEvent

logger = logging.getLogger("results")


def _error_json(request, exc: WritebackError) -> JsonResponse:
    payload = {"error": {"message": exc.error.message, "hint": exc.error.hint}, "keep_preview": exc.keep_preview}
    payload["html"] = render_to_string("results/_error.html", {"error": exc}, request=request)
    return JsonResponse(payload, status=exc.status)


# ---------------------------------------------------------------- 匯出 CSV（result-export）


@require_GET
@poll_endpoint(TEACHER, poll=False)
def export_csv(request):
    activity = reader.latest_activity()
    if activity is None:
        return _error_json(request, WritebackError("NO_ACTIVITY_RESULTS"))
    rows = csv_export.data_rows(reader.outcomes(activity))
    ExportEvent.objects.create(
        at=clock.now(), actor=request.user, activity=activity, type=ExportEvent.Type.CSV_EXPORTED, rows=len(rows)
    )
    logger.info("匯出 CSV：activity=%s rows=%s", activity.pk, len(rows))
    response = HttpResponse(csv_export.encode([csv_export.HEADERS, *rows]), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = csv_export.content_disposition(activity)
    return response


# ---------------------------------------------------------------- 寫回（answer-writeback）


@require_POST
@poll_endpoint(TEACHER, poll=False)
def writeback_preview(request):
    try:
        preview = writeback.preview(request.user)
    except WritebackError as exc:
        return _error_json(request, exc)
    html = render_to_string("results/_preview.html", {"preview": preview}, request=request)
    return JsonResponse({"html": html})


@require_POST
@poll_endpoint(TEACHER, poll=False)
def writeback_confirm(request):
    try:
        outcome = writeback.confirm(
            request.user,
            request.POST.get("preview", ""),
            request.POST.get("mode", ""),
            request.POST.getlist("fallback"),
        )
    except WritebackError as exc:
        return _error_json(request, exc)
    html = render_to_string("results/_result.html", {"outcome": outcome}, request=request)
    return JsonResponse({"html": html})
