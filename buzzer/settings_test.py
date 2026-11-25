"""測試用設定（design D4、D11）。

所有必要設定值都在執行時以 `secrets` 隨機產生，repo 中不保存任何測試用密碼或金鑰；
測試一律從 `django.conf.settings` 讀出這些值使用。這裡直接覆寫環境變數，
因此本機 `.env` 的內容不會影響測試。
"""

import os
import secrets

os.environ["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(48)
os.environ["STUDENT_DEFAULT_PASSWORD"] = "s" + secrets.token_urlsafe(12)
os.environ["TEACHER_INITIAL_PASSWORD"] = "t" + secrets.token_urlsafe(16)
os.environ["TEACHER_ACCOUNT"] = "teacher"
os.environ["SESSION_IDLE_MINUTES"] = "120"
os.environ["DJANGO_DEBUG"] = "false"

from .settings import *  # noqa: E402,F401,F403

# 測試只求速度，改用較快的雜湊；正式執行仍是 Django 預設的 PBKDF2。
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
