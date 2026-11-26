from django.shortcuts import redirect

from .permissions import home_url_for


def home(request):
    """系統首頁：依登入狀態與角色導向（user-auth spec「帳號密碼登入與角色導向」）。

    老師主頁「搶答活動」（`/teacher/`）由 `activities` 提供（buzzer-activity-core design D1）。
    """
    if not request.user.is_authenticated:
        return redirect("login")
    return redirect(home_url_for(request.user))
