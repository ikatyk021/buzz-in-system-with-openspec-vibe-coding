"""app-foundation spec「機敏資料只來自環境變數且不外洩」（task 8.1）。

以 settings_test 執行時產生的預設密碼、老師密碼與金鑰，掃描各種錯誤情境的回應內容與紀錄輸出。
"""

import logging

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.testing import create_student, create_teacher, login, login_student, login_teacher

TYPED_PASSWORD = "Typed-Wrong-Pass-123"


class _Collector(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))


@override_settings(ROOT_URLCONF="core.tests.urls_error")
class SecretLeakTests(TestCase):
    def setUp(self):
        create_teacher()
        create_student()
        create_student("B1199", "鎖定測試")
        self.collector = _Collector()
        self.collector.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(self.collector)
        self.addCleanup(logging.getLogger().removeHandler, self.collector)

    def secrets(self):
        return [
            settings.SECRET_KEY,
            settings.STUDENT_DEFAULT_PASSWORD,
            settings.TEACHER_INITIAL_PASSWORD,
            TYPED_PASSWORD,
        ]

    def test_responses_and_logs_never_contain_passwords_or_keys(self):
        anonymous = Client(raise_request_exception=False)
        responses = [
            login(anonymous, "B1103", TYPED_PASSWORD),
            login(anonymous, settings.TEACHER_ACCOUNT, TYPED_PASSWORD),
            login(anonymous, "NOBODY01", settings.TEACHER_INITIAL_PASSWORD),
            anonymous.get("/dev"),
            anonymous.get("/boom/"),
        ]
        for _ in range(5):  # 觸發鎖定訊息（用另一位學生，以免影響下面的登入）
            responses.append(login(anonymous, "B1199", TYPED_PASSWORD))

        student = Client(raise_request_exception=False)
        login_student(student)
        password_url = reverse("password_change")
        responses += [
            student.post(
                password_url,
                {"current_password": TYPED_PASSWORD, "new_password": "brand-new-pass", "confirm_password": "brand-new-pass"},
            ),
            student.post(
                password_url,
                {
                    "current_password": settings.STUDENT_DEFAULT_PASSWORD,
                    "new_password": settings.STUDENT_DEFAULT_PASSWORD,
                    "confirm_password": settings.STUDENT_DEFAULT_PASSWORD,
                },
            ),
            student.post(
                password_url,
                {"current_password": settings.STUDENT_DEFAULT_PASSWORD, "new_password": "short", "confirm_password": "short"},
            ),
            student.get(reverse("student_manage")),
            student.post(reverse("group_count"), {"group_count": "3"}),
        ]

        teacher = Client(raise_request_exception=False)
        login_teacher(teacher)
        responses += [
            teacher.get(reverse("teacher_activity")),
            teacher.get(reverse("student_manage")),
            teacher.post(reverse("student_reset_password", args=["B1103"])),
            teacher.get(reverse("student_manage")),
            teacher.get(reverse("student_home")),
        ]

        statuses = {r.status_code for r in responses}
        self.assertTrue({200, 400, 401, 403, 404, 423, 500} <= statuses, statuses)
        for response in responses:
            body = response.content.decode()
            for secret in self.secrets():
                self.assertNotIn(secret, body, f"{response.status_code} 回應含有機敏值")
        log_text = "\n".join(self.collector.lines)
        self.assertIn("Internal Server Error", log_text)
        for secret in self.secrets():
            self.assertNotIn(secret, log_text)
