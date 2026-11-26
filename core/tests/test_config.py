"""app-foundation spec「啟動時檢查必要設定」（tasks 2.1、2.2、2.4）。"""

import base64
import secrets
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from buzzer.config import ConfigError, load_config

BASE = Path("/project")
# 刻意用容易辨識的字串，確認錯誤訊息不會把設定值帶出去
VALID = {
    "DJANGO_SECRET_KEY": "k" * 40 + "-LEAK-CHECK-SECRET",
    "STUDENT_DEFAULT_PASSWORD": "LEAK-CHECK-STUDENT",
    "TEACHER_INITIAL_PASSWORD": "LEAK-CHECK-TEACHER",
}


def env(**overrides):
    values = dict(VALID)
    for key, value in overrides.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    return values


class LoadConfigTests(SimpleTestCase):
    def assert_rejected(self, environment, variable, rule_fragment):
        with self.assertRaises(ConfigError) as ctx:
            load_config(environment, BASE)
        message = str(ctx.exception)
        self.assertIn(variable, ctx.exception.variables)
        self.assertIn(variable, message)
        self.assertIn(rule_fragment, message)
        for value in environment.values():
            if len(value) >= 4:
                self.assertNotIn(value, message)
        return message

    def test_missing_required_setting(self):
        self.assert_rejected(env(STUDENT_DEFAULT_PASSWORD=None), "STUDENT_DEFAULT_PASSWORD", "必填")

    def test_blank_value_counts_as_missing(self):
        self.assert_rejected(env(DJANGO_SECRET_KEY="   "), "DJANGO_SECRET_KEY", "必填")

    def test_teacher_password_too_short(self):
        self.assert_rejected(
            env(TEACHER_INITIAL_PASSWORD="abcde"), "TEACHER_INITIAL_PASSWORD", "8–64"
        )

    def test_student_password_length(self):
        self.assert_rejected(env(STUDENT_DEFAULT_PASSWORD="abc"), "STUDENT_DEFAULT_PASSWORD", "4–64")
        self.assert_rejected(
            env(STUDENT_DEFAULT_PASSWORD="x" * 65), "STUDENT_DEFAULT_PASSWORD", "4–64"
        )

    def test_secret_key_too_short(self):
        self.assert_rejected(env(DJANGO_SECRET_KEY="short-key"), "DJANGO_SECRET_KEY", "32")

    def test_optional_values_are_checked_when_present(self):
        self.assert_rejected(env(TEACHER_ACCOUNT="t!"), "TEACHER_ACCOUNT", "4–20")
        for bad in ("abc", "4", "1441", "2.5"):
            self.assert_rejected(env(SESSION_IDLE_MINUTES=bad), "SESSION_IDLE_MINUTES", "5–1440")
        self.assert_rejected(env(DJANGO_DEBUG="maybe"), "DJANGO_DEBUG", "true 或 false")

    def test_reports_every_problem_at_once(self):
        with self.assertRaises(ConfigError) as ctx:
            load_config({}, BASE)
        self.assertEqual(
            ctx.exception.variables,
            ["DJANGO_SECRET_KEY", "STUDENT_DEFAULT_PASSWORD", "TEACHER_INITIAL_PASSWORD"],
        )

    def test_optional_values_use_defaults(self):
        config = load_config(env(TEACHER_ACCOUNT="", SESSION_IDLE_MINUTES=""), BASE)
        self.assertEqual(config.teacher_account, "teacher")
        self.assertEqual(config.session_idle_minutes, 120)
        self.assertFalse(config.debug)
        self.assertEqual(config.database_path, BASE / "db.sqlite3")

    def test_custom_values(self):
        config = load_config(
            env(TEACHER_ACCOUNT="Prof01", SESSION_IDLE_MINUTES="30", DJANGO_DEBUG="TRUE"), BASE
        )
        self.assertEqual(config.teacher_account, "Prof01")
        self.assertEqual(config.session_idle_minutes, 30)
        self.assertTrue(config.debug)

    def test_repr_hides_secrets(self):
        text = repr(load_config(env(), BASE))
        for value in VALID.values():
            self.assertNotIn(value, text)


class GoogleConfigTests(SimpleTestCase):
    """app-foundation spec「Google 串接設定的檢查」（sheets-question-import task 1.2）。"""

    # 值在執行時產生，同時當作「訊息不得含設定值」的檢查目標
    def google(self, **overrides):
        values = {
            "GOOGLE_CLIENT_ID": "leak-check-client" + secrets.token_hex(4) + ".apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET": "LEAK-CHECK-" + secrets.token_urlsafe(12),
            "GOOGLE_TOKEN_ENCRYPTION_KEY": base64.b64encode(secrets.token_bytes(32)).decode(),
        }
        values.update(overrides)
        return env(**values)

    def assert_rejected(self, environment, variable, rule_fragment):
        return LoadConfigTests.assert_rejected(self, environment, variable, rule_fragment)

    def test_all_blank_means_not_configured(self):
        config = load_config(
            env(GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET=" ", GOOGLE_TOKEN_ENCRYPTION_KEY=""), BASE
        )
        self.assertFalse(config.google_configured)
        self.assertFalse(load_config(env(), BASE).google_configured)

    def test_all_valid_means_configured(self):
        environment = self.google()
        config = load_config(environment, BASE)
        self.assertTrue(config.google_configured)
        self.assertEqual(len(config.google_token_encryption_key), 32)
        text = repr(config)
        self.assertNotIn(environment["GOOGLE_CLIENT_SECRET"], text)
        self.assertNotIn(environment["GOOGLE_TOKEN_ENCRYPTION_KEY"], text)

    def test_partial_settings_are_rejected(self):
        environment = self.google(GOOGLE_TOKEN_ENCRYPTION_KEY=None)
        message = self.assert_rejected(environment, "GOOGLE_TOKEN_ENCRYPTION_KEY", "32 bytes")
        self.assertIn("全部填寫或全部留空", message)

    def test_key_must_decode_to_32_bytes(self):
        short = base64.b64encode(secrets.token_bytes(16)).decode()
        self.assert_rejected(
            self.google(GOOGLE_TOKEN_ENCRYPTION_KEY=short), "GOOGLE_TOKEN_ENCRYPTION_KEY", "32 bytes"
        )
        self.assert_rejected(
            self.google(GOOGLE_TOKEN_ENCRYPTION_KEY="not base64 !!"),
            "GOOGLE_TOKEN_ENCRYPTION_KEY",
            "base64",
        )

    def test_client_id_and_secret_rules(self):
        self.assert_rejected(
            self.google(GOOGLE_CLIENT_ID="my-client-id-1234"),
            "GOOGLE_CLIENT_ID",
            ".apps.googleusercontent.com",
        )
        self.assert_rejected(
            self.google(GOOGLE_CLIENT_SECRET="s" * 201), "GOOGLE_CLIENT_SECRET", "1–200"
        )


class AppliedSettingsTests(TestCase):
    def test_settings_follow_design(self):
        self.assertNotIn("django.contrib.admin", settings.INSTALLED_APPS)
        self.assertEqual(settings.ALLOWED_HOSTS[:3], ["localhost", "127.0.0.1", "[::1]"])
        self.assertEqual(settings.DATABASES["default"]["OPTIONS"]["transaction_mode"], "IMMEDIATE")
        self.assertEqual(settings.SESSION_COOKIE_AGE, settings.SESSION_IDLE_MINUTES * 60)
        self.assertTrue(settings.SESSION_SAVE_EVERY_REQUEST)
        self.assertEqual(settings.TIME_ZONE, "Asia/Taipei")
        self.assertIn("whitenoise.middleware.WhiteNoiseMiddleware", settings.MIDDLEWARE)

    def test_static_files_served_without_debug(self):
        self.assertFalse(settings.DEBUG)
        response = self.client.get("/static/css/app.css")
        self.assertEqual(response.status_code, 200)


class EnvExampleTests(SimpleTestCase):
    def test_env_example_has_no_values(self):
        path = Path(settings.BASE_DIR) / ".env.example"
        keys = []
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            key, sep, value = stripped.partition("=")
            self.assertEqual(sep, "=", line)
            self.assertEqual(value, "", f"{key} 不可在 .env.example 填值")
            keys.append(key)
        self.assertEqual(
            keys,
            [
                "DJANGO_SECRET_KEY",
                "STUDENT_DEFAULT_PASSWORD",
                "TEACHER_INITIAL_PASSWORD",
                "TEACHER_ACCOUNT",
                "SESSION_IDLE_MINUTES",
                "DATABASE_PATH",
                "DJANGO_DEBUG",
                "GOOGLE_CLIENT_ID",
                "GOOGLE_CLIENT_SECRET",
                "GOOGLE_TOKEN_ENCRYPTION_KEY",
            ],
        )

    def test_env_file_is_git_ignored(self):
        gitignore = (Path(settings.BASE_DIR) / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("\n.env\n", "\n" + gitignore)
        self.assertIn("docs/requirements.pdf", gitignore)
