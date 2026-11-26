"""啟動設定的載入與檢查（app-foundation spec「啟動時檢查必要設定」、design D4）。

規則與變數名稱對齊 SpecKit 組的 `backend/src/config/env.ts`；簽章金鑰改名為
`DJANGO_SECRET_KEY`（對應 SpecKit 的 `SESSION_SECRET`）。

錯誤訊息只列出設定名稱與規則，絕不包含設定值。
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

_ACCOUNT_RE = re.compile(r"^[A-Za-z0-9]{4,20}$")
_INT_RE = re.compile(r"^\d+$")

DEFAULT_TEACHER_ACCOUNT = "teacher"
DEFAULT_SESSION_IDLE_MINUTES = 120
DEFAULT_DATABASE_FILE = "db.sqlite3"


class ConfigError(ImproperlyConfigured):
    """設定不合格。`variables` 只記錄出錯的設定名稱，方便測試檢查。"""

    def __init__(self, problems: list[tuple[str, str]]):
        self.variables = [name for name, _ in problems]
        lines = "\n".join(f"  - {name}：{rule}" for name, rule in problems)
        super().__init__(
            "環境變數設定錯誤，系統無法啟動：\n"
            f"{lines}\n"
            "請參考 .env.example 補齊 .env（或設定對應的環境變數）。"
        )


@dataclass(frozen=True)
class Config:
    secret_key: str = field(repr=False)
    student_default_password: str = field(repr=False)
    teacher_initial_password: str = field(repr=False)
    teacher_account: str
    session_idle_minutes: int
    database_path: Path
    debug: bool
    # Google 試算表串接（sheets-question-import design D2）：三者全空＝未設定
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    google_token_encryption_key: bytes = field(default=b"", repr=False)

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id)


GOOGLE_CLIENT_ID_SUFFIX = ".apps.googleusercontent.com"
GOOGLE_VARIABLES = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_TOKEN_ENCRYPTION_KEY")
GOOGLE_RULES = {
    "GOOGLE_CLIENT_ID": f"須為 1–200 字元，並以 {GOOGLE_CLIENT_ID_SUFFIX} 結尾",
    "GOOGLE_CLIENT_SECRET": "須為 1–200 字元",
    "GOOGLE_TOKEN_ENCRYPTION_KEY": "須為 base64 編碼，解碼後恰好 32 bytes",
}


def _decode_key(raw: str) -> bytes | None:
    try:
        key = base64.b64decode(raw.strip(), validate=True)
    except (binascii.Error, ValueError):
        return None
    return key if len(key) == 32 else None


def _load_google(env: Mapping[str, str], problems: list[tuple[str, str]]):
    """Google 串接的三個成組選填設定（app-foundation spec「Google 串接設定的檢查」）。"""
    values = {name: _value(env, name) for name in GOOGLE_VARIABLES}
    if all(v is None for v in values.values()):
        return "", "", b""
    group_rule = "Google 串接的三個設定須全部填寫或全部留空；"
    client_id = (values["GOOGLE_CLIENT_ID"] or "").strip()
    secret = (values["GOOGLE_CLIENT_SECRET"] or "").strip()
    key_raw = values["GOOGLE_TOKEN_ENCRYPTION_KEY"]
    key = _decode_key(key_raw) if key_raw is not None else None

    for name, value in values.items():
        if value is None:
            problems.append((name, group_rule + "必填，" + GOOGLE_RULES[name]))
    if values["GOOGLE_CLIENT_ID"] is not None and not (
        len(client_id) <= 200 and client_id.endswith(GOOGLE_CLIENT_ID_SUFFIX)
        and len(client_id) > len(GOOGLE_CLIENT_ID_SUFFIX)
    ):
        problems.append(("GOOGLE_CLIENT_ID", GOOGLE_RULES["GOOGLE_CLIENT_ID"]))
    if values["GOOGLE_CLIENT_SECRET"] is not None and not 1 <= len(secret) <= 200:
        problems.append(("GOOGLE_CLIENT_SECRET", GOOGLE_RULES["GOOGLE_CLIENT_SECRET"]))
    if key_raw is not None and key is None:
        problems.append(("GOOGLE_TOKEN_ENCRYPTION_KEY", GOOGLE_RULES["GOOGLE_TOKEN_ENCRYPTION_KEY"]))
    return client_id, secret, key or b""


def _value(env: Mapping[str, str], name: str) -> str | None:
    """空白字串視為未設定，讓 `.env.example` 中留空的選填欄位使用預設值。"""
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return None
    return raw


def load_config(env: Mapping[str, str], base_dir: Path) -> Config:
    problems: list[tuple[str, str]] = []

    secret_key = _value(env, "DJANGO_SECRET_KEY")
    if secret_key is None:
        problems.append(("DJANGO_SECRET_KEY", "必填，長度須至少 32 字元"))
    elif len(secret_key) < 32:
        problems.append(("DJANGO_SECRET_KEY", "長度須至少 32 字元"))

    student_pw = _value(env, "STUDENT_DEFAULT_PASSWORD")
    if student_pw is None:
        problems.append(("STUDENT_DEFAULT_PASSWORD", "必填，長度須為 4–64 字元"))
    elif not 4 <= len(student_pw) <= 64:
        problems.append(("STUDENT_DEFAULT_PASSWORD", "長度須為 4–64 字元"))

    teacher_pw = _value(env, "TEACHER_INITIAL_PASSWORD")
    if teacher_pw is None:
        problems.append(("TEACHER_INITIAL_PASSWORD", "必填，長度須為 8–64 字元"))
    elif not 8 <= len(teacher_pw) <= 64:
        problems.append(("TEACHER_INITIAL_PASSWORD", "長度須為 8–64 字元"))

    teacher_account = (_value(env, "TEACHER_ACCOUNT") or DEFAULT_TEACHER_ACCOUNT).strip()
    if not _ACCOUNT_RE.match(teacher_account):
        problems.append(("TEACHER_ACCOUNT", "須為 4–20 個英文字母或數字"))

    idle_raw = (_value(env, "SESSION_IDLE_MINUTES") or str(DEFAULT_SESSION_IDLE_MINUTES)).strip()
    idle_minutes = DEFAULT_SESSION_IDLE_MINUTES
    if not _INT_RE.match(idle_raw) or not 5 <= int(idle_raw) <= 1440:
        problems.append(("SESSION_IDLE_MINUTES", "須為 5–1440 的整數（單位：分鐘）"))
    else:
        idle_minutes = int(idle_raw)

    debug_raw = (_value(env, "DJANGO_DEBUG") or "false").strip().lower()
    if debug_raw not in ("true", "false"):
        problems.append(("DJANGO_DEBUG", "須為 true 或 false"))

    db_raw = _value(env, "DATABASE_PATH")
    database_path = Path(db_raw.strip()) if db_raw else Path(DEFAULT_DATABASE_FILE)
    if not database_path.is_absolute():
        database_path = base_dir / database_path

    google_client_id, google_secret, google_key = _load_google(env, problems)

    if problems:
        raise ConfigError(problems)

    return Config(
        secret_key=secret_key,
        student_default_password=student_pw,
        teacher_initial_password=teacher_pw,
        teacher_account=teacher_account,
        session_idle_minutes=idle_minutes,
        database_path=database_path,
        debug=debug_raw == "true",
        google_client_id=google_client_id,
        google_client_secret=google_secret,
        google_token_encryption_key=google_key,
    )
