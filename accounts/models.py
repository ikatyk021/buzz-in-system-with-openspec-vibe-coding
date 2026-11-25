"""使用者模型（design D3）。老師與學生共用一張表，以 role 區分，對應 SpecKit 的 users 表。"""

import math
from datetime import timedelta

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import Q
from django.utils.crypto import salted_hmac

# 登入失敗鎖定（user-auth spec「連續登入失敗鎖定」；數值與 SpecKit 的 LOGIN_LOCK 相同）
LOCK_MAX_FAILURES = 5
LOCK_WINDOW = timedelta(minutes=15)
LOCK_DURATION = timedelta(minutes=15)

TEACHER_DISPLAY_NAME = "老師"


def normalize_account(value: str | None) -> str:
    """帳號（學號）去除前後空白並統一為大寫；比對因此不分大小寫。"""
    return (value or "").strip().upper()


class UserManager(BaseUserManager):
    use_in_migrations = True

    def get_by_natural_key(self, account):
        return self.get(account=normalize_account(account))

    def create_user(self, account, display_name, role, password, using_default_password=False):
        user = self.model(
            account=normalize_account(account),
            display_name=display_name,
            role=role,
            using_default_password=using_default_password,
        )
        user.set_password(password)
        user.save(using=self._db)
        return user

    def students(self):
        return self.filter(role=User.Role.STUDENT)


class User(AbstractBaseUser):
    class Role(models.TextChoices):
        TEACHER = "TEACHER", "老師"
        STUDENT = "STUDENT", "學生"

    account = models.CharField("帳號", max_length=20, unique=True)
    display_name = models.CharField("姓名", max_length=50)
    role = models.CharField("角色", max_length=10, choices=Role.choices)
    using_default_password = models.BooleanField("使用預設密碼", default=False)
    group_number = models.PositiveSmallIntegerField("組別", null=True, blank=True)
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    failed_window_started_at = models.DateTimeField(null=True, blank=True)
    locked_until = models.DateTimeField(null=True, blank=True)
    # 老師重設密碼時加 1，讓該使用者所有裝置的 session 失效；自己改密碼不變（design D6）
    session_version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "account"
    REQUIRED_FIELDS = ["display_name", "role"]

    class Meta:
        ordering = ["account"]
        constraints = [
            models.CheckConstraint(
                condition=Q(role__in=["TEACHER", "STUDENT"]), name="user_role_valid"
            ),
            models.CheckConstraint(
                condition=Q(group_number__isnull=True) | (Q(role="STUDENT") & Q(group_number__gte=1)),
                name="user_group_student_only_positive",
            ),
        ]

    def __str__(self):
        return f"{self.account} {self.display_name}"

    def save(self, *args, **kwargs):
        self.account = normalize_account(self.account)
        super().save(*args, **kwargs)

    @property
    def is_teacher(self) -> bool:
        return self.role == self.Role.TEACHER

    @property
    def is_student(self) -> bool:
        return self.role == self.Role.STUDENT

    @property
    def group_label(self) -> str:
        return "未分配" if self.group_number is None else f"第 {self.group_number} 組"

    # ── session 驗證摘要 ──────────────────────────────────────────
    def _get_session_auth_hash(self, secret=None):
        """以 session_version 取代密碼雜湊計算摘要：自己改密碼不會登出其他裝置，
        老師重設密碼（session_version + 1）則讓所有裝置立即登出（與 SpecKit 相同）。"""
        return salted_hmac(
            "accounts.User.session_auth_hash",
            f"{self.pk}:{self.session_version}",
            secret=secret,
            algorithm="sha256",
        ).hexdigest()

    # ── 登入失敗鎖定 ──────────────────────────────────────────────
    def is_locked(self, now) -> bool:
        return self.locked_until is not None and self.locked_until > now

    def lock_minutes_remaining(self, now) -> int:
        seconds = max(1, math.ceil((self.locked_until - now).total_seconds()))
        return math.ceil(seconds / 60)

    def register_login_failure(self, now) -> None:
        """視窗過期或鎖定已到期就重新計數；15 分鐘內第 5 次失敗鎖定 15 分鐘。"""
        window_expired = (
            self.failed_window_started_at is None
            or now - self.failed_window_started_at >= LOCK_WINDOW
            or (self.locked_until is not None and self.locked_until <= now)
        )
        if window_expired:
            self.failed_login_count = 1
            self.failed_window_started_at = now
        else:
            self.failed_login_count += 1
        self.locked_until = now + LOCK_DURATION if self.failed_login_count >= LOCK_MAX_FAILURES else None
        self.save(
            update_fields=[
                "failed_login_count",
                "failed_window_started_at",
                "locked_until",
                "updated_at",
            ]
        )

    def clear_login_failures(self, save=True) -> None:
        self.failed_login_count = 0
        self.failed_window_started_at = None
        self.locked_until = None
        if save:
            self.save(
                update_fields=[
                    "failed_login_count",
                    "failed_window_started_at",
                    "locked_until",
                    "updated_at",
                ]
            )
