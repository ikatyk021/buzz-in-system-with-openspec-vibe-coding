"""account-management spec：建立學生、學生清單、修改密碼、重設密碼（tasks 6.1–6.5）。"""

from datetime import timedelta

from django.conf import settings
from django.test import Client, TestCase
from django.urls import get_resolver, reverse
from django.utils import timezone

from accounts.models import User
from core.testing import (
    create_student,
    create_teacher,
    login,
    login_student,
    login_teacher,
    set_group_count,
)


class CreateStudentTests(TestCase):
    def setUp(self):
        create_teacher()
        login_teacher(self.client)

    def create(self, student_id, name):
        return self.client.post(reverse("student_create"), {"student_id": student_id, "name": name})

    def test_create_student(self):
        response = self.create("b1103", "王小明")
        self.assertRedirects(response, reverse("student_manage"), fetch_redirect_response=False)
        page = self.client.get(reverse("student_manage"))
        self.assertContains(page, "已建立 B1103 王小明")
        student = User.objects.get(account="B1103")
        self.assertEqual(student.role, User.Role.STUDENT)
        self.assertIsNone(student.group_number)
        self.assertTrue(student.using_default_password)
        self.assertTrue(student.check_password(settings.STUDENT_DEFAULT_PASSWORD))
        self.assertContains(page, "未分配")

    def test_new_student_can_login_with_default_password(self):
        self.create("B1103", "王小明")
        response = login_student(Client())
        self.assertRedirects(response, reverse("student_home"), fetch_redirect_response=False)

    def test_duplicate_account_regardless_of_case(self):
        self.create("B1103", "王小明")
        student = User.objects.get(account="B1103")
        student.set_password("custom-password-1")
        student.group_number = None
        student.save()
        response = self.create("b1103", "冒名者")
        self.assertContains(response, "學號 B1103 已存在", status_code=409)
        self.assertEqual(User.objects.filter(account="B1103").count(), 1)
        student.refresh_from_db()
        self.assertEqual(student.display_name, "王小明")
        self.assertTrue(student.check_password("custom-password-1"))

    def test_double_submit_creates_only_one(self):
        first = self.create("B2001", "陳同學")
        second = self.create("B2001", "陳同學")
        self.assertEqual(first.status_code, 302)
        self.assertContains(second, "學號 B2001 已存在", status_code=409)
        self.assertEqual(User.objects.filter(account="B2001").count(), 1)

    def test_invalid_student_ids(self):
        for bad in ("ab1", "A" * 21, "B11 03", "B1103!", "學號1234"):
            response = self.create(bad, "王小明")
            self.assertContains(response, "學號格式不正確", status_code=400)
            self.assertContains(response, "學號須為 4–20 個英文字母或數字", status_code=400)
        response = self.create("   ", "王小明")
        self.assertContains(response, "請輸入學號", status_code=400)
        self.assertEqual(User.objects.students().count(), 0)

    def test_boundary_lengths_are_accepted(self):
        self.assertEqual(self.create("ABCD", "甲").status_code, 302)
        self.assertEqual(self.create("A" * 20, "乙" * 50).status_code, 302)

    def test_invalid_names(self):
        response = self.create("B1103", "   ")
        self.assertContains(response, "請輸入姓名", status_code=400)
        self.assertContains(response, "姓名須為 1–50 個字元", status_code=400)
        response = self.create("B1103", "名" * 51)
        self.assertContains(response, "姓名過長", status_code=400)

    def test_duplicate_names_are_allowed(self):
        self.create("B1103", "王小明")
        self.assertEqual(self.create("B1104", "王小明").status_code, 302)


class StudentListTests(TestCase):
    def test_list_shows_group_and_default_password_flag(self):
        create_teacher()
        create_student("B1101", "甲同學", group=None)
        create_student("B1102", "乙同學")
        changed = create_student("B1103", "丙同學")
        changed.set_password("changed-password")
        changed.using_default_password = False
        changed.save()
        set_group_count(2)
        User.objects.filter(account="B1102").update(group_number=2)
        login_teacher(self.client)
        html = self.client.get(reverse("student_manage")).content.decode()
        self.assertIn("學生清單（3 人）", html)
        for account in ("B1101", "B1102", "B1103"):
            self.assertIn(account, html)
        self.assertEqual(html.count(">預設密碼<"), 2)
        self.assertEqual(html.count(">已自訂<"), 1)
        self.assertIn("第 2 組", html)


class ChangePasswordTests(TestCase):
    url = reverse("password_change")

    def setUp(self):
        self.student = create_student()
        login_student(self.client)

    def change(self, current, new, confirm=None, client=None):
        return (client or self.client).post(
            self.url,
            {
                "current_password": current,
                "new_password": new,
                "confirm_password": new if confirm is None else confirm,
            },
        )

    def test_change_success(self):
        response = self.change(settings.STUDENT_DEFAULT_PASSWORD, "brand-new-pass")
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url), "密碼已更新，下次登入請使用新密碼")
        self.student.refresh_from_db()
        self.assertFalse(self.student.using_default_password)
        self.assertEqual(login(Client(), "B1103", "brand-new-pass").status_code, 302)
        self.assertContains(
            login(Client(), "B1103", settings.STUDENT_DEFAULT_PASSWORD),
            "帳號或密碼錯誤",
            status_code=401,
        )

    def test_other_devices_stay_logged_in(self):
        other_device = Client()
        login_student(other_device)
        self.change(settings.STUDENT_DEFAULT_PASSWORD, "brand-new-pass")
        self.assertEqual(self.client.get(reverse("student_home")).status_code, 200)
        self.assertEqual(other_device.get(reverse("student_home")).status_code, 200)

    def test_wrong_current_password(self):
        response = self.change("not-my-password", "brand-new-pass")
        self.assertContains(response, "目前密碼不正確", status_code=400)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(settings.STUDENT_DEFAULT_PASSWORD))

    def test_new_password_rules(self):
        cases = [
            ("short1", None, "新密碼至少 8 個字元"),
            ("x" * 65, None, "新密碼最多 64 個字元"),
            ("brand-new-pass", "brand-new-pas", "兩次輸入的新密碼不一致"),
            ("", None, "請輸入新密碼"),
        ]
        for new, confirm, message in cases:
            response = self.change(settings.STUDENT_DEFAULT_PASSWORD, new, confirm)
            self.assertContains(response, message, status_code=400)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(settings.STUDENT_DEFAULT_PASSWORD))

    def test_new_password_cannot_equal_default(self):
        teacher = create_teacher()
        teacher_client = Client()
        login_teacher(teacher_client)
        # settings_test 產生的預設密碼長度 ≥ 8，所以不會先被長度規則擋下
        default = settings.STUDENT_DEFAULT_PASSWORD
        response = self.change(settings.TEACHER_INITIAL_PASSWORD, default, client=teacher_client)
        self.assertContains(response, "新密碼不可與預設密碼相同", status_code=400)
        teacher.refresh_from_db()
        self.assertTrue(teacher.check_password(settings.TEACHER_INITIAL_PASSWORD))

    def test_teacher_can_change_own_password(self):
        create_teacher()
        teacher_client = Client()
        login_teacher(teacher_client)
        response = self.change(
            settings.TEACHER_INITIAL_PASSWORD, "teacher-new-pass", client=teacher_client
        )
        self.assertRedirects(response, self.url)
        self.assertEqual(
            login(Client(), settings.TEACHER_ACCOUNT, "teacher-new-pass").status_code, 302
        )

    def test_default_password_login_is_not_forced_to_change(self):
        response = login_student(Client())
        self.assertRedirects(response, reverse("student_home"), fetch_redirect_response=False)
        html = self.client.get(reverse("student_home")).content.decode()
        for nag in ("請修改", "建議修改", "請更改", "預設密碼"):
            self.assertNotIn(nag, html)


class ResetPasswordTests(TestCase):
    def setUp(self):
        create_teacher()
        self.student = create_student()
        self.student.set_password("forgotten-pass")
        self.student.using_default_password = False
        self.student.save()
        login_teacher(self.client)

    def reset(self, account="B1103"):
        return self.client.post(reverse("student_reset_password", args=[account]))

    def test_reset_logs_out_every_device(self):
        device1, device2 = Client(), Client()
        login(device1, "B1103", "forgotten-pass")
        login(device2, "B1103", "forgotten-pass")
        response = self.reset()
        self.assertRedirects(response, reverse("student_manage"), fetch_redirect_response=False)
        self.assertContains(
            self.client.get(reverse("student_manage")), "已將 B1103 王小明 的密碼重設為預設密碼"
        )
        for device in (device1, device2):
            self.assertRedirects(device.get(reverse("student_home")), reverse("login"))
        self.assertEqual(login_student(Client()).status_code, 302)
        self.assertContains(
            login(Client(), "B1103", "forgotten-pass"), "帳號或密碼錯誤", status_code=401
        )
        self.student.refresh_from_db()
        self.assertTrue(self.student.using_default_password)

    def test_reset_unlocks_student(self):
        now = timezone.now()
        User.objects.filter(pk=self.student.pk).update(
            failed_login_count=5,
            failed_window_started_at=now,
            locked_until=now + timedelta(minutes=15),
        )
        self.reset()
        self.assertEqual(login_student(Client()).status_code, 302)

    def test_reset_requires_confirmation_in_page(self):
        html = self.client.get(reverse("student_manage")).content.decode()
        self.assertIn(
            'data-confirm="確定要將 B1103 王小明 的密碼重設為預設密碼嗎？該學生所有裝置都會被登出。"',
            html,
        )

    def test_reset_unknown_student(self):
        response = self.reset("NOBODY01")
        self.assertContains(response, "找不到學號 NOBODY01 的學生", status_code=404)

    def test_teacher_account_cannot_be_reset(self):
        response = self.reset(settings.TEACHER_ACCOUNT)
        self.assertEqual(response.status_code, 404)


class NoBulkFeaturesTests(TestCase):
    def test_only_expected_routes_exist(self):
        names = {name for name in get_resolver().reverse_dict.keys() if isinstance(name, str)}
        self.assertEqual(
            names,
            {
                "home",
                "teacher_activity",
                "teacher_questions",
                "login",
                "logout",
                "password_change",
                "student_manage",
                "student_create",
                "student_reset_password",
                "group_count",
                "group_assign",
                "student_home",
                "student_group_select",
                # sheets-question-import：題目匯入與 Google 帳號連結（沒有名單匯入、刪除帳號等功能）
                "question_read",
                "question_draft_annotations",
                "question_draft_preview",
                "question_draft_confirm",
                "question_set_reimport",
                "question_set_clear",
                "google_connect",
                "google_callback",
                "google_disconnect",
                # buzzer-activity-core：搶答活動的輪詢與操作（沒有開發工具或模擬操作的路由）
                "activity_teacher_state",
                "activity_start",
                "activity_open",
                "activity_close",
                "activity_back_to_waiting",
                "activity_end",
                "activity_question_result",
                "student_buzzer",
                "student_buzzer_state",
                "student_buzzer_submit",
                # activity-extras：重新開放已結束的題目
                "activity_reopen",
                # sheets-writeback-csv-export：寫回預覽、確認寫回、匯出結果 CSV
                "writeback_preview",
                "writeback_confirm",
                "export_csv",
            },
        )

    def test_student_manage_page_has_no_import_delete_or_rename(self):
        create_teacher()
        login_teacher(self.client)
        html = self.client.get(reverse("student_manage")).content.decode()
        for word in ("匯入", "刪除", "修改姓名", "批次"):
            self.assertNotIn(word, html)
