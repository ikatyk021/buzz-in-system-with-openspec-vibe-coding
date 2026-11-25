"""user-auth spec：登入、角色導向、鎖定、登出、閒置逾時、權限（tasks 5.1–5.5）。"""

from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.sessions.models import Session
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from core.testing import (
    create_student,
    create_teacher,
    get_group_count,
    login,
    login_student,
    login_teacher,
)


class LoginTests(TestCase):
    def setUp(self):
        self.teacher = create_teacher()
        self.student = create_student()

    def test_teacher_lands_on_activity_page(self):
        response = login_teacher(self.client)
        self.assertRedirects(response, reverse("teacher_activity"))
        page = self.client.get(reverse("teacher_activity"))
        self.assertContains(page, "搶答活動")

    def test_student_login_with_lowercase_and_spaces(self):
        response = login(self.client, " b1103 ", settings.STUDENT_DEFAULT_PASSWORD)
        self.assertRedirects(response, reverse("student_home"))

    def test_password_is_not_trimmed(self):
        response = login(self.client, "B1103", f" {settings.STUDENT_DEFAULT_PASSWORD} ")
        self.assertContains(response, "帳號或密碼錯誤", status_code=401)

    def test_logged_in_user_opening_login_or_home_is_redirected(self):
        login_student(self.client)
        self.assertRedirects(self.client.get(reverse("login")), reverse("student_home"))
        self.assertRedirects(self.client.get(reverse("home")), reverse("student_home"))

    def test_anonymous_home_goes_to_login(self):
        self.assertRedirects(self.client.get(reverse("home")), reverse("login"))

    def test_wrong_password_and_unknown_account_show_same_message(self):
        wrong = login(self.client, "B1103", "wrong-password")
        unknown = login(self.client, "NOBODY01", "wrong-password")
        for response in (wrong, unknown):
            self.assertEqual(response.status_code, 401)
            self.assertContains(response, "帳號或密碼錯誤", status_code=401)
            self.assertContains(response, "請確認學號（帳號）與密碼後再試一次", status_code=401)
        self.assertNotIn("不存在", unknown.content.decode())

    def test_missing_fields_are_named(self):
        response = login(self.client, "B1103", "")
        self.assertContains(response, "請輸入密碼", status_code=400)
        self.assertContains(response, "請在「密碼」欄位輸入密碼", status_code=400)
        response = login(self.client, "   ", "x")
        self.assertContains(response, "請輸入學號或帳號", status_code=400)
        self.assertContains(response, 'value="   "', status_code=400)


class LockoutTests(TestCase):
    def setUp(self):
        self.student = create_student()
        self.start = timezone.now()

    def fail_at(self, when):
        with mock.patch("django.utils.timezone.now", return_value=when):
            return login(self.client, "B1103", "wrong-password")

    def login_at(self, when):
        with mock.patch("django.utils.timezone.now", return_value=when):
            return login_student(self.client)

    def test_fifth_failure_locks_for_15_minutes(self):
        for i in range(4):
            response = self.fail_at(self.start + timedelta(minutes=i))
            self.assertContains(response, "帳號或密碼錯誤", status_code=401)
        response = self.fail_at(self.start + timedelta(minutes=4))
        self.assertContains(response, "嘗試次數過多，請 15 分鐘後再試", status_code=423)
        self.assertContains(response, "如忘記密碼，請洽老師重設", status_code=423)

    def test_correct_password_rejected_while_locked(self):
        for i in range(5):
            self.fail_at(self.start + timedelta(seconds=i))
        response = self.login_at(self.start + timedelta(minutes=5, seconds=30))
        self.assertContains(response, "請 10 分鐘後再試", status_code=423)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_lock_expires_and_counter_resets(self):
        for i in range(5):
            self.fail_at(self.start + timedelta(seconds=i))
        response = self.login_at(self.start + timedelta(minutes=16))
        self.assertRedirects(response, reverse("student_home"))
        self.student.refresh_from_db()
        self.assertEqual(self.student.failed_login_count, 0)
        self.assertIsNone(self.student.locked_until)

    def test_failures_older_than_window_start_a_new_count(self):
        for i in range(4):
            self.fail_at(self.start + timedelta(minutes=i))
        response = self.fail_at(self.start + timedelta(minutes=16))
        self.assertContains(response, "帳號或密碼錯誤", status_code=401)
        self.student.refresh_from_db()
        self.assertEqual(self.student.failed_login_count, 1)

    def test_successful_login_resets_failures(self):
        for i in range(4):
            self.fail_at(self.start + timedelta(seconds=i))
        self.login_at(self.start + timedelta(minutes=1))
        self.client.post(reverse("logout"))
        response = self.fail_at(self.start + timedelta(minutes=2))
        self.assertContains(response, "帳號或密碼錯誤", status_code=401)

    def test_unknown_account_is_never_locked(self):
        for _ in range(6):
            response = login(self.client, "NOBODY01", "x")
        self.assertContains(response, "帳號或密碼錯誤", status_code=401)


class LogoutAndSessionTests(TestCase):
    def setUp(self):
        self.teacher = create_teacher()
        self.student = create_student()

    def test_logout_invalidates_this_device(self):
        login_teacher(self.client)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertRedirects(self.client.get(reverse("student_manage")), reverse("login"))
        response = self.client.post(
            reverse("student_create"), {"student_id": "B2001", "name": "新同學"}
        )
        self.assertRedirects(response, reverse("login"))
        self.assertFalse(User.objects.filter(account="B2001").exists())

    def test_logout_requires_post(self):
        login_teacher(self.client)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)

    def test_logout_on_one_device_keeps_the_other(self):
        device1, device2 = Client(), Client()
        login_student(device1)
        login_student(device2)
        device1.post(reverse("logout"))
        self.assertEqual(device2.get(reverse("student_home")).status_code, 200)
        self.assertRedirects(device1.get(reverse("student_home")), reverse("login"))

    def test_idle_timeout_requires_login_again(self):
        login_student(self.client)
        Session.objects.update(expire_date=timezone.now() - timedelta(seconds=1))
        self.assertRedirects(self.client.get(reverse("student_home")), reverse("login"))

    def test_activity_extends_the_idle_window(self):
        login_student(self.client)
        Session.objects.update(expire_date=timezone.now() + timedelta(minutes=1))
        self.client.get(reverse("student_home"))
        session = Session.objects.get()
        remaining = session.expire_date - timezone.now()
        self.assertGreater(remaining, timedelta(minutes=settings.SESSION_IDLE_MINUTES - 1))


class PermissionTests(TestCase):
    teacher_get_routes = ["teacher_activity", "teacher_questions", "student_manage"]

    def setUp(self):
        self.teacher = create_teacher()
        self.student = create_student()
        self.other = create_student(account="B1104", name="李小華")

    def teacher_post_requests(self):
        return [
            (reverse("student_create"), {"student_id": "B3001", "name": "偷建立"}),
            (reverse("student_reset_password", args=["B1104"]), {}),
            (reverse("group_count"), {"group_count": "5"}),
            (reverse("group_assign"), {"account": "B1104", "group": "1"}),
        ]

    def test_student_cannot_use_teacher_pages(self):
        login_student(self.client)
        for name in self.teacher_get_routes:
            response = self.client.get(reverse(name))
            self.assertContains(response, "此功能僅限老師使用", status_code=403)
            self.assertContains(response, "請回到首頁，或以正確的帳號登入", status_code=403)
            self.assertContains(response, "回到首頁", status_code=403)

    def test_student_cannot_submit_teacher_actions(self):
        login_student(self.client)
        before_password = User.objects.get(account="B1104").password
        for url, data in self.teacher_post_requests():
            response = self.client.post(url, data)
            self.assertContains(response, "此功能僅限老師使用", status_code=403)
        self.assertFalse(User.objects.filter(account="B3001").exists())
        other = User.objects.get(account="B1104")
        self.assertEqual(other.password, before_password)
        self.assertIsNone(other.group_number)
        self.assertEqual(get_group_count(), 0)

    def test_teacher_cannot_open_student_pages(self):
        login_teacher(self.client)
        response = self.client.get(reverse("student_home"))
        self.assertContains(response, "此頁僅限學生使用", status_code=403)
        response = self.client.post(reverse("student_group_select"), {"group": "1"})
        self.assertContains(response, "此頁僅限學生使用", status_code=403)

    def test_anonymous_users_are_sent_to_login(self):
        for name in self.teacher_get_routes + ["student_home", "password_change"]:
            self.assertRedirects(self.client.get(reverse(name)), reverse("login"))
        for url, data in self.teacher_post_requests():
            self.assertRedirects(self.client.post(url, data), reverse("login"))
        self.assertEqual(get_group_count(), 0)

    def test_no_registration_page(self):
        for path in ("/register/", "/signup/", "/accounts/signup/", "/admin/"):
            self.assertEqual(self.client.get(path).status_code, 404)
