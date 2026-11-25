"""測試共用工具。密碼一律從 settings 讀取（settings_test 於執行時隨機產生），不寫死任何值。"""

from django.conf import settings
from django.urls import reverse

from accounts.models import TEACHER_DISPLAY_NAME, User
from teams.models import GroupSettings


def create_teacher() -> User:
    return User.objects.create_user(
        settings.TEACHER_ACCOUNT,
        TEACHER_DISPLAY_NAME,
        User.Role.TEACHER,
        settings.TEACHER_INITIAL_PASSWORD,
    )


def create_student(account="B1103", name="王小明", group=None) -> User:
    student = User.objects.create_user(
        account,
        name,
        User.Role.STUDENT,
        settings.STUDENT_DEFAULT_PASSWORD,
        using_default_password=True,
    )
    if group is not None:
        student.group_number = group
        student.save()
    return student


def set_group_count(count: int) -> None:
    GroupSettings.objects.update_or_create(pk=1, defaults={"group_count": count})


def get_group_count() -> int:
    return GroupSettings.load().group_count


def login(client, account, password):
    return client.post(reverse("login"), {"account": account, "password": password})


def login_teacher(client):
    return login(client, settings.TEACHER_ACCOUNT, settings.TEACHER_INITIAL_PASSWORD)


def login_student(client, account="B1103", password=None):
    return login(client, account, password or settings.STUDENT_DEFAULT_PASSWORD)
