"""伺服器端權限檢查（user-auth spec「伺服器端權限檢查」、design D7）。

所有頁面與操作都由這裡的裝飾器把關，不只是隱藏畫面上的按鈕。
需要登入的頁面一律加上 no-store，登出後按瀏覽器上一頁不會看到快取的內容。
"""

from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers

from .errors import UserError

TEACHER = "TEACHER"
STUDENT = "STUDENT"
FORBIDDEN_HINT = "請回到首頁，或以正確的帳號登入"
FORBIDDEN_TEXT = {
    TEACHER: "此功能僅限老師使用",
    STUDENT: "此頁僅限學生使用",
}


def home_url_for(user) -> str:
    """登入後依角色導向：老師到「搶答活動」主頁，學生到學生首頁。"""
    if user.role == TEACHER:
        return reverse("teacher_activity")
    return reverse("student_home")


def _guard(view, role=None):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            messages.info(request, "請先登入後再繼續")
            response = redirect("login")
        elif role is not None and user.role != role:
            response = render(
                request,
                "403.html",
                {"error": UserError(FORBIDDEN_TEXT[role], FORBIDDEN_HINT)},
                status=403,
            )
        else:
            response = view(request, *args, **kwargs)
        add_never_cache_headers(response)
        return response

    return wrapper


def login_required(view):
    return _guard(view)


def teacher_required(view):
    return _guard(view, TEACHER)


def student_required(view):
    return _guard(view, STUDENT)
