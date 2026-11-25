"""google-sheets-integration spec：Google 帳號的連結、失敗處理、保存與延續、中斷、未設定（tasks 3.1～3.3）。"""

import logging
from datetime import timedelta

from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from core.testing import create_student, login_student, login_teacher
from google_sheets.errors import SheetsError
from google_sheets.logging import RedactOAuthParams
from google_sheets.models import GoogleConnection, OAuthState
from google_sheets.services import GoogleAuthService
from questions.models import QuestionEvent, QuestionSet

from .helpers import QuestionTestCase, single_sample_doc


class ConnectTests(QuestionTestCase):
    def test_not_connected_page(self):
        page = self.page()
        self.assertContains(page, "請先連結 Google 帳號，才能讀取學習單")
        self.assertContains(page, "連結 Google 帳號</button>")
        self.assertContains(page, 'name="link"')
        self.assertRegex(page.content.decode(), r'id="sheet-link"[^>]*disabled')

    def test_consent_connects(self):
        response = self.connect_google()
        self.assertRedirects(response, reverse("teacher_questions"), fetch_redirect_response=False)
        self.assertNotIn("code", response["Location"])
        page = self.client.get(response["Location"])
        self.assertContains(page, "已完成 Google 帳號連結")
        self.assertContains(page, "已連結 Google 帳號：teacher@example.com")
        self.assertContains(page, "中斷 Google 連結")
        conn = GoogleConnection.objects.get(user=self.teacher)
        stored = " ".join([conn.refresh_token_enc, conn.access_token_enc or "", conn.scopes])
        for secret in self.google.issued_secrets:
            self.assertNotIn(secret, stored)
        self.assertEqual(QuestionEvent.objects.get().type, "GOOGLE_CONNECTED")
        self.assertFalse(OAuthState.objects.exists())

    def test_auth_url_uses_fixed_callback(self):
        auth_url, _state = self.start_connect()
        self.assertIn("redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fteacher%2Fgoogle%2Fcallback%2F", auth_url)

    def assert_failed(self, response, text):
        page = self.client.get(response["Location"])
        self.assertContains(page, text)
        self.assertContains(page, "連結 Google 帳號</button>")
        self.assertFalse(GoogleConnection.objects.exists())

    def test_cancel_on_google_page(self):
        _url, state = self.start_connect()
        response = self.client.get(reverse("google_callback"), {"state": state, "error": "access_denied"})
        self.assert_failed(response, "未完成 Google 帳號連結，請再試一次")

    def test_scope_not_granted(self):
        self.google.granted_scope = "openid email"
        response = self.connect_google()
        self.assert_failed(response, "需要同意存取 Google 試算表，才能匯入學習單")
        self.assertEqual(len(self.google.revoked), 1)

    def test_expired_state(self):
        auth_url, state = self.start_connect()
        OAuthState.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        code = self.google.approve(auth_url)
        response = self.client.get(reverse("google_callback"), {"state": state, "code": code})
        self.assert_failed(response, "連結請求已失效，請重新按「連結 Google 帳號」")

    def test_state_can_be_used_once(self):
        auth_url, state = self.start_connect()
        code = self.google.approve(auth_url)
        self.client.get(reverse("google_callback"), {"state": state, "code": code})
        GoogleConnection.objects.all().delete()
        response = self.client.get(reverse("google_callback"), {"state": state, "code": code})
        self.assert_failed(response, "連結請求已失效")

    def test_state_from_another_session_or_unknown(self):
        auth_url, state = self.start_connect()
        code = self.google.approve(auth_url)
        other = Client(HTTP_HOST="localhost:8000")
        login_teacher(other)
        response = other.get(reverse("google_callback"), {"state": state, "code": code})
        page = other.get(response["Location"])
        self.assertContains(page, "連結請求已失效")
        self.assertFalse(GoogleConnection.objects.exists())
        response = self.client.get(reverse("google_callback"), {"state": "unknown", "code": code})
        self.assert_failed(response, "連結請求已失效")

    def test_exchange_failure(self):
        self.google.fail("exchange_code", 500, "INTERNAL")
        response = self.connect_google()
        self.assert_failed(response, "暫時無法完成 Google 帳號連結，請稍後再試")

    def test_only_from_localhost(self):
        other = Client(HTTP_HOST="127.0.0.1:8000")
        login_teacher(other)
        response = other.post(reverse("google_connect"))
        page = other.get(response["Location"])
        self.assertContains(page, "Google 帳號連結只能從 localhost 開啟")
        self.assertContains(page, "請改用 http://localhost:8000 開啟題目管理後再連結")
        self.assertFalse(OAuthState.objects.exists())

    def test_unauthenticated_callback_goes_to_login(self):
        response = Client(HTTP_HOST="localhost:8000").get(reverse("google_callback"), {"state": "s", "code": "c"})
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)


class DisconnectTests(QuestionTestCase):
    def test_disconnect_keeps_question_set(self):
        self.connect_google()
        book = self.add_single()
        self.import_doc(book, single_sample_doc())
        page = self.page()
        self.assertContains(page, "確定要中斷 Google 連結嗎？已匯入的題目集會保留，之後要匯入需重新連結。")
        response = self.client.post(reverse("google_disconnect"))
        page = self.client.get(response["Location"])
        self.assertContains(page, "已中斷 Google 連結")
        self.assertContains(page, "請先連結 Google 帳號，才能讀取學習單")
        self.assertFalse(GoogleConnection.objects.exists())
        self.assertTrue(QuestionSet.objects.exists())
        self.assertEqual(len(self.google.revoked), 1)
        self.assertEqual(
            list(QuestionEvent.objects.values_list("type", flat=True)),
            ["GOOGLE_CONNECTED", "IMPORTED", "GOOGLE_DISCONNECTED"],
        )

    def test_revoke_failure_still_disconnects(self):
        self.connect_google()
        self.google.fail("revoke", 0, "NETWORK")
        self.client.post(reverse("google_disconnect"))
        self.assertFalse(GoogleConnection.objects.exists())


class TokenTests(QuestionTestCase):
    def setUp(self):
        super().setUp()
        self.connect_google()
        self.service = GoogleAuthService()

    def expire_access(self):
        GoogleConnection.objects.update(access_token_expires_at=timezone.now() + timedelta(seconds=30))

    def test_uses_stored_token_until_near_expiry(self):
        self.service.access_token(self.teacher)
        self.assertNotIn("refresh", self.google.calls)
        self.expire_access()
        old_refresh = GoogleConnection.objects.get().refresh_token_enc
        token = self.service.access_token(self.teacher)
        self.assertIn("refresh", self.google.calls)
        self.assertIn(token, self.google.access_tokens)
        # 延續的回應沒有新的 refresh token 時保留原本的
        self.assertEqual(GoogleConnection.objects.get().refresh_token_enc, old_refresh)

    def test_revoked_on_google_side(self):
        self.google.revoke_everything()
        self.expire_access()
        with self.assertRaises(SheetsError) as ctx:
            self.service.access_token(self.teacher)
        self.assertEqual(ctx.exception.code, "GOOGLE_AUTH_EXPIRED")
        self.assertFalse(GoogleConnection.objects.exists())

    def test_undecryptable_token_counts_as_expired(self):
        GoogleConnection.objects.update(refresh_token_enc="v1.AAAA.BBBB", access_token_enc=None)
        with self.assertRaises(SheetsError) as ctx:
            self.service.access_token(self.teacher)
        self.assertEqual(ctx.exception.code, "GOOGLE_AUTH_EXPIRED")
        self.assertFalse(GoogleConnection.objects.exists())

    def test_expired_auth_page_shows_reconnect(self):
        book = self.add_single()
        self.google.revoke_everything()
        self.expire_access()
        response = self.read(book)
        self.assertContains(response, "Google 帳號授權已失效", status_code=409)
        self.assertContains(response, "請重新連結 Google 帳號", status_code=409)
        self.assertContains(response, "連結 Google 帳號</button>", status_code=409)


@override_settings(GOOGLE_CONFIGURED=False)
class NotConfiguredTests(QuestionTestCase):
    def test_page_and_other_features(self):
        page = self.page()
        self.assertContains(page, "系統尚未設定 Google 試算表串接")
        self.assertContains(page, "請聯絡系統管理者")
        self.assertNotContains(page, "連結 Google 帳號</button>")
        self.assertEqual(self.client.get(reverse("student_manage")).status_code, 200)
        response = self.client.post(reverse("google_connect"))
        self.assertContains(self.client.get(response["Location"]), "系統尚未設定 Google 試算表串接")
        self.assertFalse(OAuthState.objects.exists())


@override_settings(GOOGLE_CONFIGURED=False, GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="", GOOGLE_TOKEN_ENCRYPTION_KEY=b"")
class TrulyEmptySettingsTests(QuestionTestCase):
    """三個 GOOGLE_* 真的留空（沒有加密金鑰）時，每個 Google 相關操作都回報「尚未設定」而不是錯誤頁。"""

    def test_every_google_route_reports_not_configured(self):
        book = self.add_single()
        response = self.read(book)
        self.assertContains(response, "系統尚未設定 Google 試算表串接", status_code=503)
        for method, name, data in (
            ("post", "google_connect", {}),
            ("get", "google_callback", {"state": "x", "code": "y"}),
            ("post", "google_disconnect", {}),
            ("post", "question_set_reimport", {}),
        ):
            response = getattr(self.client, method)(reverse(name), data)
            self.assertEqual(response.status_code, 302, name)
        page = self.page()
        self.assertContains(page, "系統尚未設定 Google 試算表串接")
        self.assertFalse(GoogleConnection.objects.exists())


class StudentAccessTests(QuestionTestCase):
    def test_student_cannot_connect(self):
        create_student()
        student = Client(HTTP_HOST="localhost:8000")
        login_student(student)
        for method, name in (("post", "google_connect"), ("get", "google_callback"), ("post", "google_disconnect")):
            response = getattr(student, method)(reverse(name))
            self.assertContains(response, "此功能僅限老師使用", status_code=403)
        self.assertFalse(OAuthState.objects.exists())


class RedactTests(QuestionTestCase):
    def test_server_request_log_hides_code_and_state(self):
        record = logging.LogRecord(
            "django.server", logging.INFO, __file__, 1, '"%s" %s %s',
            ('GET /teacher/google/callback/?state=abcSTATE&code=4/0SECRETCODE&scope=email HTTP/1.1', "302", "0"),
            None,
        )
        RedactOAuthParams().filter(record)
        text = record.getMessage()
        self.assertNotIn("abcSTATE", text)
        self.assertNotIn("SECRETCODE", text)
        self.assertIn("state=[已遮蔽]", text)
        self.assertIn("scope=email", text)
        # settings.LOGGING 已把過濾器掛在 runserver 的請求紀錄上
        self.assertTrue(
            any(isinstance(f, RedactOAuthParams) for f in logging.getLogger("django.server").filters)
        )
