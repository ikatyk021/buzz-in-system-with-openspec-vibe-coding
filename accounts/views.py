from django.contrib import messages
from django.contrib.auth import login, logout
from django.shortcuts import redirect, render
from django.utils.cache import add_never_cache_headers
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from core.errors import UserErrorException
from core.permissions import home_url_for, login_required, teacher_required
from teams.services import group_overview

from . import services
from .models import User


# ── 登入／登出（design D6）──────────────────────────────────────────
@sensitive_post_parameters("password")
def login_view(request):
    if request.user.is_authenticated:
        return redirect(home_url_for(request.user))

    context = {"account": "", "field_errors": {}, "error": None}
    status = 200
    if request.method == "POST":
        account = request.POST.get("account", "")
        password = request.POST.get("password", "")
        context["account"] = account
        field_errors = services.validate_login_input(account, password)
        if field_errors:
            context["field_errors"] = field_errors
            status = 400
        else:
            try:
                user = services.authenticate_account(account, password)
            except UserErrorException as exc:
                context["error"] = exc.error
                status = exc.status
            else:
                login(request, user)
                return redirect(home_url_for(user))
    response = render(request, "accounts/login.html", context, status=status)
    add_never_cache_headers(response)
    return response


@require_POST
def logout_view(request):
    """只清除目前這個裝置的 session，其他裝置不受影響。"""
    logout(request)
    return redirect("login")


# ── 修改自己的密碼 ──────────────────────────────────────────────────
@sensitive_post_parameters("current_password", "new_password", "confirm_password")
@login_required
def password_change(request):
    field_errors = {}
    status = 200
    if request.method == "POST":
        field_errors = services.change_own_password(
            request.user,
            request.POST.get("current_password", ""),
            request.POST.get("new_password", ""),
            request.POST.get("confirm_password", ""),
        )
        if not field_errors:
            messages.success(request, "密碼已更新，下次登入請使用新密碼")
            return redirect("password_change")
        status = 400
    return render(
        request, "accounts/password_change.html", {"field_errors": field_errors}, status=status
    )


# ── 學生管理頁（teacher-navigation spec「學生管理畫面」）─────────────
def render_student_manage(request, status=200, **extra):
    """學生管理頁：建立學生與學生清單、組別管理。各 POST 操作失敗時也用這個函式重新顯示。"""
    overview = group_overview()
    context = {
        "nav_current": "students",
        "students": list(User.objects.students().order_by("account")),
        "create_values": {"student_id": "", "name": ""},
        "create_errors": {},
        "create_error": None,
        "groups": overview,
        "group_choices": range(1, overview.group_count + 1),
        "count_value": str(overview.group_count),
        "count_error": None,
        "count_blocking": [],
        "assign_error": None,
    }
    context.update(extra)
    context["student_count"] = len(context["students"])
    return render(request, "accounts/student_manage.html", context, status=status)


@teacher_required
def student_manage(request):
    return render_student_manage(request)


@require_POST
@teacher_required
def student_create(request):
    student_id, name, errors = services.validate_new_student(
        request.POST.get("student_id", ""), request.POST.get("name", "")
    )
    values = {"student_id": request.POST.get("student_id", ""), "name": request.POST.get("name", "")}
    if errors:
        return render_student_manage(request, 400, create_values=values, create_errors=errors)
    try:
        student = services.create_student(student_id, name)
    except UserErrorException as exc:
        return render_student_manage(
            request, exc.status, create_values=values, create_errors={exc.field: exc.error}
        )
    messages.success(request, f"已建立 {student.account} {student.display_name}")
    return redirect("student_manage")


@require_POST
@teacher_required
def student_reset_password(request, account):
    try:
        student = services.reset_student_password(account)
    except UserErrorException as exc:
        return render_student_manage(request, exc.status, create_error=exc.error)
    messages.success(request, f"已將 {student.account} {student.display_name} 的密碼重設為預設密碼")
    return redirect("student_manage")
