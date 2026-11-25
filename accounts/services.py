"""帳號相關的業務規則（user-auth、account-management spec）。

錯誤訊息與修正提示的文字對齊 SpecKit 組的 authService／accountService／schemas。
"""

import re

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.errors import UserError, UserErrorException

from .models import TEACHER_DISPLAY_NAME, User, normalize_account

INVALID_CREDENTIALS = UserError("帳號或密碼錯誤", "請確認學號（帳號）與密碼後再試一次")
STUDENT_ID_HINT = "學號須為 4–20 個英文字母或數字，不可含空白或符號"
NAME_HINT = "姓名須為 1–50 個字元"
NEW_PASSWORD_HINT = "新密碼須為 8–64 個字元，且不可與預設密碼相同"
_STUDENT_ID_RE = re.compile(r"[A-Za-z0-9]{4,20}")


# ── 登入 ────────────────────────────────────────────────────────────
def validate_login_input(account: str, password: str) -> dict[str, UserError]:
    errors = {}
    if not account.strip():
        errors["account"] = UserError("請輸入學號或帳號", "請在「學號／帳號」欄位輸入你的學號")
    elif len(account.strip()) > 64:
        errors["account"] = UserError("學號或帳號過長", "請確認輸入的學號是否正確")
    if not password:
        errors["password"] = UserError("請輸入密碼", "請在「密碼」欄位輸入密碼")
    elif len(password) > 128:
        errors["password"] = UserError("密碼過長", "密碼最多 128 個字元")
    return errors


def _locked_error(user: User, now) -> UserError:
    minutes = user.lock_minutes_remaining(now)
    return UserError(f"嘗試次數過多，請 {minutes} 分鐘後再試", "如忘記密碼，請洽老師重設")


def authenticate_account(account: str, password: str) -> User:
    """驗證帳號密碼並處理鎖定；失敗時丟出 UserErrorException。

    - 帳號不存在時仍做一次密碼雜湊，讓回應時間與密碼錯誤相近，避免從時間差推測帳號是否存在。
    - 鎖定期間不比對密碼、也不累計失敗次數；鎖定只針對存在的帳號（與 SpecKit 相同）。
    """
    now = timezone.now()
    failure = None
    # 失敗次數必須寫入資料庫，所以錯誤在交易結束後才丟出（在交易內丟出會被 rollback）。
    with transaction.atomic():
        user = User.objects.filter(account=normalize_account(account)).first()
        if user is not None and user.is_locked(now):
            failure = UserErrorException(_locked_error(user, now), status=423)
        elif user is None:
            make_password(password)
            failure = UserErrorException(INVALID_CREDENTIALS, status=401)
        elif not user.check_password(password):
            user.register_login_failure(now)
            if user.is_locked(now):
                failure = UserErrorException(_locked_error(user, now), status=423)
            else:
                failure = UserErrorException(INVALID_CREDENTIALS, status=401)
        elif user.failed_login_count or user.locked_until or user.failed_window_started_at:
            user.clear_login_failures()
    if failure is not None:
        raise failure
    return user


# ── 老師帳號初始化 ──────────────────────────────────────────────────
def ensure_teacher() -> tuple[User, bool]:
    """依設定建立老師帳號；已存在時不修改任何資料（user-auth spec「老師帳號初始化」）。"""
    account = normalize_account(settings.TEACHER_ACCOUNT)
    existing = User.objects.filter(account=account).first()
    if existing is not None:
        return existing, False
    teacher = User.objects.create_user(
        account,
        TEACHER_DISPLAY_NAME,
        User.Role.TEACHER,
        settings.TEACHER_INITIAL_PASSWORD,
    )
    return teacher, True


# ── 學生帳號 ────────────────────────────────────────────────────────
def validate_new_student(student_id: str, name: str) -> tuple[str, str, dict[str, UserError]]:
    errors = {}
    sid = (student_id or "").strip()
    if not sid:
        errors["student_id"] = UserError("請輸入學號", STUDENT_ID_HINT)
    elif not _STUDENT_ID_RE.fullmatch(sid):
        errors["student_id"] = UserError("學號格式不正確", STUDENT_ID_HINT)
    clean_name = (name or "").strip()
    if not clean_name:
        errors["name"] = UserError("請輸入姓名", NAME_HINT)
    elif len(clean_name) > 50:
        errors["name"] = UserError("姓名過長", NAME_HINT)
    return sid.upper(), clean_name, errors


def _student_exists(account: str) -> UserErrorException:
    return UserErrorException(
        UserError(
            f"學號 {account} 已存在",
            "學號不分大小寫；如需重設該生密碼，請在學生清單使用「重設密碼」",
        ),
        status=409,
        field="student_id",
    )


def create_student(account: str, name: str) -> User:
    """建立學生帳號：帳號＝學號、密碼＝預設密碼、組別＝未分配。連按兩次只會建立一個。"""
    try:
        with transaction.atomic():
            if User.objects.filter(account=account).exists():
                raise _student_exists(account)
            return User.objects.create_user(
                account,
                name,
                User.Role.STUDENT,
                settings.STUDENT_DEFAULT_PASSWORD,
                using_default_password=True,
            )
    except IntegrityError:
        raise _student_exists(account) from None


def student_not_found(account: str) -> UserErrorException:
    return UserErrorException(
        UserError(f"找不到學號 {account} 的學生", "請確認學號是否正確，或先建立該學生帳號"),
        status=404,
    )


def reset_student_password(account: str) -> User:
    """重設為預設密碼、解除鎖定，並讓該學生所有裝置登出（session_version + 1）。"""
    account = normalize_account(account)
    with transaction.atomic():
        student = User.objects.students().filter(account=account).first()
        if student is None:
            raise student_not_found(account)
        student.set_password(settings.STUDENT_DEFAULT_PASSWORD)
        student.using_default_password = True
        student.session_version += 1
        student.clear_login_failures(save=False)
        student.save()
    return student


# ── 修改自己的密碼 ──────────────────────────────────────────────────
def change_own_password(user: User, current: str, new: str, confirm: str) -> dict[str, UserError]:
    """回傳欄位錯誤；空字典代表修改成功。session_version 不變，所有裝置維持登入。"""
    errors = {}
    if not current:
        errors["current_password"] = UserError("請輸入目前密碼", "請輸入你現在登入使用的密碼")
    if not new:
        errors["new_password"] = UserError("請輸入新密碼", NEW_PASSWORD_HINT)
    elif len(new) < 8:
        errors["new_password"] = UserError("新密碼至少 8 個字元", NEW_PASSWORD_HINT)
    elif len(new) > 64:
        errors["new_password"] = UserError("新密碼最多 64 個字元", NEW_PASSWORD_HINT)
    if not confirm:
        errors["confirm_password"] = UserError("請再次輸入新密碼", "兩次輸入的新密碼必須相同")
    elif new != confirm:
        errors["confirm_password"] = UserError("兩次輸入的新密碼不一致", "請在兩個欄位輸入相同的新密碼")
    if errors:
        return errors

    if not user.check_password(current):
        return {"current_password": UserError("目前密碼不正確", "請重新輸入目前使用中的密碼")}
    if new == settings.STUDENT_DEFAULT_PASSWORD:
        return {"new_password": UserError("新密碼不可與預設密碼相同", "請設定一組只有你知道的密碼")}

    user.set_password(new)
    user.using_default_password = False
    user.save(update_fields=["password", "using_default_password", "updated_at"])
    return {}
