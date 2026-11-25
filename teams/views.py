from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from accounts.views import render_student_manage
from core.errors import UserErrorException
from core.permissions import student_required, teacher_required

from . import services
from .models import GroupSettings


# ── 老師（在學生管理頁的「組別管理」區塊操作）────────────────────────
@require_POST
@teacher_required
def group_count(request):
    raw = request.POST.get("group_count", "")
    try:
        new_count = services.parse_group_count(raw)
        services.set_group_count(new_count)
    except UserErrorException as exc:
        return render_student_manage(
            request,
            exc.status,
            count_value=raw,
            count_error=exc.error,
            count_blocking=exc.details or [],
        )
    messages.success(request, f"組數已更新為 {new_count}")
    return redirect("student_manage")


@require_POST
@teacher_required
def group_assign(request):
    try:
        student = services.assign_group(
            request.POST.get("account", ""), request.POST.get("group", "")
        )
    except UserErrorException as exc:
        return render_student_manage(request, exc.status, assign_error=exc.error)
    messages.success(
        request, f"已將 {student.account} {student.display_name} 改為{student.group_label}"
    )
    return redirect("student_manage")


# ── 學生首頁與自選組別 ──────────────────────────────────────────────
def _render_student_home(request, status=200, error=None):
    request.user.refresh_from_db(fields=["group_number"])
    group_count = GroupSettings.load().group_count
    return render(
        request,
        "teams/student_home.html",
        {
            "group_count": group_count,
            "group_choices": range(1, group_count + 1),
            "error": error,
        },
        status=status,
    )


@student_required
def student_home(request):
    return _render_student_home(request)


@require_POST
@student_required
def student_group_select(request):
    try:
        group_number = services.self_select_group(request.user, request.POST.get("group", ""))
    except UserErrorException as exc:
        return _render_student_home(request, exc.status, exc.error)
    messages.success(request, f"已加入第 {group_number} 組")
    return redirect("student_home")
