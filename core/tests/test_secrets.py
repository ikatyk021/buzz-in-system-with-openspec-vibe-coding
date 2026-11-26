"""app-foundation spec「機敏資料只來自環境變數且不外洩」（task 8.1）。

以 settings_test 執行時產生的預設密碼、老師密碼與金鑰，掃描各種錯誤情境的回應內容與紀錄輸出。
"""

import base64
import json
import logging
import os

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.testing import create_student, create_teacher, login, login_student, login_teacher
from google_sheets.models import GoogleConnection, OAuthState
from questions.tests.helpers import QuestionTestCase, single_sample_doc
from results.tests.helpers import WritebackTestCase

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


class ActivitySecretLeakTests(TestCase):
    """app-foundation spec「機敏資料只來自環境變數且不外洩」的搶答活動部分（buzzer-activity-core task 10.1）。

    輪詢、送出、老師操作與結果端點的回應（含錯誤回應）都不得出現密碼與金鑰；活動事件紀錄不含答案內容。
    """

    def setUp(self):
        from activities.tests.helpers import make_groups, make_question_set

        self.teacher = create_teacher()
        make_question_set(self.teacher)
        self.members = make_groups(1, 1)

    def secrets(self):
        return [settings.SECRET_KEY, settings.STUDENT_DEFAULT_PASSWORD, settings.TEACHER_INITIAL_PASSWORD]

    def test_activity_endpoints_never_contain_passwords_or_keys(self):
        from activities import presence, recovery
        from activities.models import ActivityEvent
        from activities.services import open_activity

        self.addCleanup(presence.reset)  # 學生搶答頁會記錄在線（記憶體），不影響其他測試

        teacher = Client(raise_request_exception=False)
        login_teacher(teacher)
        student = Client(raise_request_exception=False)
        login_student(student, self.members[1][0].account)
        anonymous = Client(raise_request_exception=False)

        responses = [
            teacher.get(reverse("teacher_activity")),
            teacher.get(reverse("activity_teacher_state")),
            teacher.post(reverse("activity_start")),
            teacher.post(reverse("activity_start")),  # 409：已有進行中的活動
        ]
        question = open_activity().questions.get(position=1)
        secret_answer = "只在送出紀錄中的答案內容"
        responses += [
            teacher.post(reverse("activity_open"), {"question": question.pk, "seconds": "abc"}),  # 400
            teacher.post(reverse("activity_open"), {"question": question.pk, "seconds": "60"}),
            student.get(reverse("student_buzzer")),
            student.get(reverse("student_buzzer_state")),
            student.post(reverse("student_buzzer_submit"), {"question": question.pk, "answer_0": secret_answer}),
            student.post(reverse("student_buzzer_submit"), {"question": question.pk, "answer_0": "again"}),  # 409
            student.post(reverse("activity_end")),  # 403
            teacher.get(reverse("activity_teacher_state")),
            teacher.get(reverse("activity_question_result", args=[question.pk])),  # 404：尚未結束
            teacher.post(reverse("activity_close"), {"question": question.pk}),
            teacher.get(reverse("activity_question_result", args=[question.pk])),
            student.get(reverse("student_buzzer_state")),
            anonymous.get(reverse("student_buzzer_state")),  # 401
        ]
        # activity-extras：重新開放（含錯誤回應）、重新啟動取消作答後含提示的老師畫面
        reopen = reverse("activity_reopen")
        responses += [
            teacher.post(reopen, {"question": question.pk, "seconds": "60"}),  # 409：未確認
            teacher.post(reopen, {"question": question.pk, "seconds": "601", "confirm": "1"}),  # 400
            student.post(reopen, {"question": question.pk, "seconds": "60", "confirm": "1"}),  # 403
            anonymous.post(reopen, {"question": question.pk, "confirm": "1"}),  # 401
            teacher.post(reopen, {"question": question.pk, "seconds": "60", "confirm": "1"}),
            student.post(reverse("student_buzzer_submit"), {"question": question.pk, "answer_0": secret_answer}),
        ]
        recovery.recover_after_restart()
        responses += [
            teacher.get(reverse("activity_teacher_state")),
            teacher.get(reverse("teacher_activity")),
            student.get(reverse("student_buzzer_state")),
            teacher.post(reverse("activity_end")),
            teacher.get(reverse("teacher_activity")),
        ]
        self.assertIn("伺服器重新啟動", responses[-4].content.decode())
        statuses = {r.status_code for r in responses}
        self.assertTrue({200, 400, 401, 403, 404, 409} <= statuses, statuses)
        for response in responses:
            body = response.content.decode()
            for secret in self.secrets():
                self.assertNotIn(secret, body, f"{response.status_code} 回應含有機敏值")
        events = json.dumps(list(ActivityEvent.objects.values()), default=str, ensure_ascii=False)
        self.assertNotIn(secret_answer, events)
        for secret in self.secrets():
            self.assertNotIn(secret, events)


class GoogleSecretLeakTests(QuestionTestCase):
    """app-foundation spec「機敏資料只來自環境變數且不外洩」的 Google 部分（sheets-question-import task 7.1）。

    Google 用戶端密鑰、權杖加密金鑰，以及 FakeGoogle 在執行時發出的授權碼、access／refresh token，
    不得出現在任何回應內容、轉址網址與紀錄中；資料庫中也找不到明文權杖。
    """

    def setUp(self):
        super().setUp()
        self.collector = _Collector()
        self.collector.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(self.collector)
        self.addCleanup(logging.getLogger().removeHandler, self.collector)

    def secrets(self):
        key = settings.GOOGLE_TOKEN_ENCRYPTION_KEY
        return [
            settings.GOOGLE_CLIENT_SECRET,
            os.environ["GOOGLE_TOKEN_ENCRYPTION_KEY"],
            base64.urlsafe_b64encode(key).decode(),
            *self.google.issued_secrets,
        ]

    def test_google_flows_never_leak_secrets(self):
        responses = [self.page()]
        auth_url, state = self.start_connect()
        code = self.google.approve(auth_url)
        responses.append(self.client.get(reverse("google_callback"), {"state": state, "code": code}))
        responses.append(self.page())
        book = self.add_single()
        responses.append(self.read(book))
        responses.append(self.page())
        responses.append(self.save(single_sample_doc()))
        responses.append(self.save({"questions": []}, revision=0))  # 409
        responses.append(self.preview())
        responses.append(self.confirm())
        responses.append(self.page())
        # 一次 Google 錯誤與一次授權失效
        self.google.fail("get_spreadsheet", 500, "INTERNAL")
        responses.append(self.read(book))
        self.google.revoke_everything()
        GoogleConnection.objects.update(access_token_expires_at=timezone.now())
        responses.append(self.read(book))
        responses.append(self.client.post(reverse("google_disconnect")))
        responses.append(self.page())

        self.assertIn(503, {r.status_code for r in responses})
        self.assertIn(409, {r.status_code for r in responses})
        self.assertGreaterEqual(len(self.google.issued_secrets), 3)  # 授權碼、access token、refresh token
        for response in responses:
            text = response.content.decode() + response.get("Location", "")
            for secret in self.secrets():
                self.assertNotIn(secret, text, f"{response.status_code} 回應含有機敏值")
        self.assertNotIn(settings.GOOGLE_CLIENT_SECRET, auth_url)
        log_text = "\n".join(self.collector.lines)
        self.assertIn("Google 請求失敗", log_text)
        for secret in self.secrets():
            self.assertNotIn(secret, log_text)

    def test_database_has_no_plaintext_tokens(self):
        self.start_connect()
        self.connect_google()
        stored = json.dumps(
            [list(GoogleConnection.objects.values()), list(OAuthState.objects.values())], default=str
        )
        self.assertTrue(GoogleConnection.objects.exists())
        for secret in self.google.issued_secrets:
            self.assertNotIn(secret, stored)


class WritebackSecretLeakTests(WritebackTestCase):
    """寫回與匯出（sheets-writeback-csv-export task 7.1）：回應、紀錄與寫回／匯出紀錄表都不含機敏值，
    寫回／匯出紀錄表與紀錄輸出也不含答案文字。"""

    def setUp(self):
        super().setUp()
        self.collector = _Collector()
        self.collector.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(self.collector)
        self.addCleanup(logging.getLogger().removeHandler, self.collector)

    def secrets(self):
        key = settings.GOOGLE_TOKEN_ENCRYPTION_KEY
        return [
            settings.SECRET_KEY,
            settings.STUDENT_DEFAULT_PASSWORD,
            settings.TEACHER_INITIAL_PASSWORD,
            settings.GOOGLE_CLIENT_SECRET,
            os.environ["GOOGLE_TOKEN_ENCRYPTION_KEY"],
            base64.urlsafe_b64encode(key).decode(),
            *self.google.issued_secrets,
        ]

    def test_writeback_and_export_never_leak_secrets(self):
        import re

        from google_sheets.testing import area_of
        from results.models import ExportEvent

        answer = "寫回用的祕密答案"
        self.start()
        self.finish(1, 1, answers={1: [answer]})
        self.finish(2, 2)
        teacher = self.teacher_client()
        preview_url, confirm_url = reverse("writeback_preview"), reverse("writeback_confirm")

        def preview_id(response):
            return re.search(r'data-preview="([^"]+)"', json.loads(response.content)["html"]).group(1)

        responses = [teacher.get(reverse("teacher_activity")), teacher.post(preview_url)]
        responses.append(teacher.post(confirm_url, {"preview": preview_id(responses[-1])}))
        responses.append(teacher.get(reverse("export_csv")))
        # 受保護範圍、Google 錯誤與授權失效
        self.google.protect(self.book.spreadsheet_id, 0, area_of("G:G"))
        self.sheet.set("G5", "")
        responses.append(teacher.post(preview_url))
        responses.append(teacher.post(confirm_url, {"preview": preview_id(responses[-1])}))
        self.google.fail("get_spreadsheet", 500, "INTERNAL")
        responses.append(teacher.post(preview_url))
        self.google.revoke_everything()
        GoogleConnection.objects.update(access_token_expires_at=timezone.now())
        responses.append(teacher.post(preview_url))
        responses.append(self.student_client(1).post(preview_url))

        self.assertEqual({r.status_code for r in responses}, {200, 403, 409, 503})
        for response in responses:
            text = response.content.decode("utf-8", errors="replace")
            for secret in self.secrets():
                self.assertNotIn(secret, text, f"{response.status_code} 回應含有機敏值")
        events = json.dumps(list(ExportEvent.objects.values()), default=str, ensure_ascii=False)
        self.assertEqual(ExportEvent.objects.count(), 3)  # 寫回成功、寫回失敗（受保護範圍）、匯出
        log_text = "\n".join(self.collector.lines)
        self.assertIn("寫回完成", log_text)
        for text in (events, log_text):
            self.assertNotIn(answer, text)
            for secret in self.secrets():
                self.assertNotIn(secret, text)
