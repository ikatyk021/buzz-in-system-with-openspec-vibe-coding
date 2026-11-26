"""測試用設定（design D4、D11）。

所有必要設定值都在執行時以 `secrets` 隨機產生，repo 中不保存任何測試用密碼或金鑰；
測試一律從 `django.conf.settings` 讀出這些值使用。這裡直接覆寫環境變數，
因此本機 `.env` 的內容不會影響測試。
"""

import base64
import os
import secrets
import tempfile

os.environ["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(48)
os.environ["STUDENT_DEFAULT_PASSWORD"] = "s" + secrets.token_urlsafe(12)
os.environ["TEACHER_INITIAL_PASSWORD"] = "t" + secrets.token_urlsafe(16)
os.environ["TEACHER_ACCOUNT"] = "teacher"
os.environ["SESSION_IDLE_MINUTES"] = "120"
os.environ["DJANGO_DEBUG"] = "false"
# Google 串接設定同樣在執行時隨機產生，測試預設為「已設定」（sheets-question-import design D2）
os.environ["GOOGLE_CLIENT_ID"] = "test-" + secrets.token_hex(8) + ".apps.googleusercontent.com"
os.environ["GOOGLE_CLIENT_SECRET"] = "gs-" + secrets.token_urlsafe(24)
os.environ["GOOGLE_TOKEN_ENCRYPTION_KEY"] = base64.b64encode(secrets.token_bytes(32)).decode()

from .settings import *  # noqa: E402,F401,F403

# 測試資料庫改用系統暫存資料夾中的檔案（buzzer-activity-core design D14）：記憶體資料庫在多執行緒下
# 不會等待寫入鎖，並行送出的測試需要真正的檔案。檔名含行程編號，同時執行多份測試也不會互相干擾。
DATABASES["default"]["TEST"] = {  # noqa: F405
    "NAME": os.path.join(tempfile.gettempdir(), f"buzzer-test-{os.getpid()}.sqlite3"),
}

# 測試只求速度，改用較快的雜湊；正式執行仍是 Django 預設的 PBKDF2。
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# 測試一律不連網：沒有被 FakeGoogle 或替身取代的 Google 呼叫會直接失敗（design D16）
GOOGLE_ALLOW_NETWORK = False

# 測試刻意觸發的 Google 錯誤不印到主控台；紀錄仍會往上傳給 root（機敏資料掃描測試會檢查）
LOGGING["handlers"]["null"] = {"class": "logging.NullHandler"}  # noqa: F405
LOGGING["loggers"]["google_sheets"]["handlers"] = ["null"]  # noqa: F405
LOGGING["loggers"]["results"]["handlers"] = ["null"]  # noqa: F405
