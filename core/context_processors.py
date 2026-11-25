"""老師側邊選單的項目（teacher-navigation spec、design D13）。

固定三項、順序不可變。目前項目由各頁面在 context 中以 `nav_current` 指定。
"""

from django.urls import reverse

TEACHER_NAV = (
    ("activity", "搶答活動", "teacher_activity"),
    ("questions", "題目管理", "teacher_questions"),
    ("students", "學生管理", "student_manage"),
)


def teacher_nav(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or getattr(user, "role", None) != "TEACHER":
        return {}
    return {
        "teacher_nav": [
            {"key": key, "label": label, "url": reverse(url_name)}
            for key, label, url_name in TEACHER_NAV
        ]
    }
