"""Django 設定。所有機敏值只來自環境變數（本機以 `.env` 提供），見 design D4。"""

import os
from pathlib import Path

from dotenv import load_dotenv

from .config import load_config

BASE_DIR = Path(__file__).resolve().parent.parent

# 讀取 repo 根目錄的 .env（若存在）；已設定的環境變數優先，不會被覆蓋。
load_dotenv(BASE_DIR / ".env")
_config = load_config(os.environ, BASE_DIR)

SECRET_KEY = _config.secret_key
DEBUG = _config.debug
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]

# 本系統專用設定（名稱含 PASSWORD，Django 的錯誤報告會自動遮蔽）
STUDENT_DEFAULT_PASSWORD = _config.student_default_password
TEACHER_INITIAL_PASSWORD = _config.teacher_initial_password
TEACHER_ACCOUNT = _config.teacher_account
SESSION_IDLE_MINUTES = _config.session_idle_minutes

# Google 試算表串接（sheets-question-import design D2）。三者全空時 GOOGLE_CONFIGURED 為 False，
# 系統照常運作，只有題目匯入顯示「尚未設定」。名稱含 SECRET／KEY，Django 的錯誤報告會自動遮蔽。
GOOGLE_CLIENT_ID = _config.google_client_id
GOOGLE_CLIENT_SECRET = _config.google_client_secret
GOOGLE_TOKEN_ENCRYPTION_KEY = _config.google_token_encryption_key
GOOGLE_CONFIGURED = _config.google_configured
# 測試設定會改為 False：任何沒有被替身取代的 Google 呼叫都會直接失敗（design D16）
GOOGLE_ALLOW_NETWORK = True

INSTALLED_APPS = [
    # activities 排在 staticfiles 之前：Django 以排在前面的 app 的同名指令為準，
    # activities 的 runserver 會在伺服器開始服務前執行重新啟動恢復（activity-extras design D4）
    "activities",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
    "accounts",
    "teams",
    "google_sheets",
    "questions",
    "results",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # 輪詢請求不儲存 session、不延長閒置時間（buzzer-activity-core design D10）
    "core.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "buzzer.urls"
WSGI_APPLICATION = "buzzer.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.teacher_nav",
            ],
        },
    },
]

# SQLite：交易一開始就取得寫入鎖，避免讀轉寫時出現 database is locked（design D9）。
# WAL 模式讓輪詢的讀取與送出的寫入互不阻擋（buzzer-activity-core design D13）。
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _config.database_path,
        "OPTIONS": {
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
            "init_command": "PRAGMA journal_mode=WAL;",
        },
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 帳號與登入（design D3、D6）
AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = []  # 密碼規則由 accounts 自行檢查（8–64 字元、不得等於預設密碼）
LOGIN_URL = "login"

# 閒置逾時：每次請求都重新計算到期時間（user-auth spec「閒置逾時」）
SESSION_COOKIE_AGE = SESSION_IDLE_MINUTES * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

LANGUAGE_CODE = "zh-hant"
TIME_ZONE = "Asia/Taipei"
USE_I18N = True
USE_TZ = True

# 靜態檔：本機以 runserver 執行，WhiteNoise 直接從 static/ 提供，不需要 collectstatic（design D5）
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = DEBUG

# 紀錄（sheets-question-import design D4）：runserver 的請求紀錄遮蔽 Google 導回網址中的 code／state；
# Google 串接的警告只記錄狀態碼與錯誤種類，印在主控台。
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact_oauth": {"()": "google_sheets.logging.RedactOAuthParams"}},
    "formatters": {
        "django.server": {
            "()": "django.utils.log.ServerFormatter",
            "format": "[{server_time}] {message}",
            "style": "{",
        }
    },
    "handlers": {
        "django.server": {"level": "INFO", "class": "logging.StreamHandler", "formatter": "django.server"},
        "console": {"class": "logging.StreamHandler"},
    },
    "loggers": {
        "django.server": {
            "handlers": ["django.server"],
            "level": "INFO",
            "propagate": False,
            "filters": ["redact_oauth"],
        },
        "google_sheets": {"handlers": ["console"], "level": "WARNING"},
        # 寫回與匯出：只記錄代碼與計數（sheets-writeback-csv-export design D9）
        "results": {"handlers": ["console"], "level": "INFO"},
    },
}

del _config
