"""啟動設定的載入與檢查（app-foundation spec「啟動時檢查必要設定」、design D4）。

規則與變數名稱對齊 SpecKit 組的 `backend/src/config/env.ts`；簽章金鑰改名為
`DJANGO_SECRET_KEY`（對應 SpecKit 的 `SESSION_SECRET`）。

錯誤訊息只列出設定名稱與規則，絕不包含設定值。
"""

from __future__ import annotations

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
    )
