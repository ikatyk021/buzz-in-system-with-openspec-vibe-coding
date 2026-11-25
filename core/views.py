from django.shortcuts import redirect, render

from .permissions import home_url_for, teacher_required


def home(request):
    """系統首頁：依登入狀態與角色導向（user-auth spec「帳號密碼登入與角色導向」）。"""
    if not request.user.is_authenticated:
        return redirect("login")
    return redirect(home_url_for(request.user))


@teacher_required
def teacher_activity(request):
    """老師主頁「搶答活動」。內容在 buzzer-activity-core 加入（design D8）。"""
    return render(request, "core/teacher_activity.html", {"nav_current": "activity"})


@teacher_required
def teacher_questions(request):
    """「題目管理」。內容在 sheets-question-import 加入（design D8）。"""
    return render(request, "core/teacher_questions.html", {"nav_current": "questions"})
