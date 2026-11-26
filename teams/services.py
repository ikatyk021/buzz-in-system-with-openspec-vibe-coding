"""組別管理的業務規則（group-management spec、design D9）。

錯誤訊息與修正提示的文字對齊 SpecKit 組的 groupService／GroupManagePanel。
所有「讀取目前狀態再寫入」的操作都在交易中完成；SQLite 的 IMMEDIATE 交易模式
讓交易一開始就取得寫入鎖，因此檢查與寫入之間不會被其他請求插隊。

題目作答中不可變更組別或組數（buzzer-activity-core design D11）：三個寫入操作都在自己的交易內
先呼叫 `activities.services.assert_group_change_allowed()`，與開放題目互相序列化。
"""

import re
from dataclasses import dataclass, field

from django.db import transaction

from accounts.models import User, normalize_account
from core.errors import UserError, UserErrorException

from .models import MAX_GROUP_COUNT, GroupSettings

_INT_RE = re.compile(r"\d+")
COUNT_ERROR = UserError("組數必須是 0–50 的整數", "請輸入 0 到 50 之間的整數")


@dataclass
class GroupView:
    number: int
    members: list = field(default_factory=list)

    @property
    def member_count(self) -> int:
        return len(self.members)


@dataclass
class GroupOverview:
    group_count: int
    groups: list
    unassigned: list


def group_overview() -> GroupOverview:
    """每一組（含 0 人的組）的編號、成員與人數，以及未分組名單。"""
    count = GroupSettings.load().group_count
    groups = [GroupView(n) for n in range(1, count + 1)]
    unassigned = []
    for student in User.objects.students().order_by("account"):
        if student.group_number is None:
            unassigned.append(student)
        elif 1 <= student.group_number <= count:
            groups[student.group_number - 1].members.append(student)
    return GroupOverview(count, groups, unassigned)


def _assert_group_change_allowed() -> None:
    # 在函式內 import，teams 不在模組層級依賴 activities（design D1）
    from activities.services import assert_group_change_allowed

    assert_group_change_allowed()


def _range_error(group_count: int) -> UserErrorException:
    if group_count == 0:
        error = UserError("目前沒有可選的組別", "請先設定組數")
    else:
        error = UserError(f"可選範圍為 1–{group_count}", f"請選擇 1–{group_count} 之間的組別")
    return UserErrorException(error, status=400, field="group")


def _parse_group_number(raw: str, group_count: int) -> int:
    value = (raw or "").strip()
    if not _INT_RE.fullmatch(value) or not 1 <= int(value) <= group_count:
        raise _range_error(group_count)
    return int(value)


# ── 老師：設定組數 ──────────────────────────────────────────────────
def parse_group_count(raw: str) -> int:
    value = (raw or "").strip()
    if not _INT_RE.fullmatch(value) or int(value) > MAX_GROUP_COUNT:
        raise UserErrorException(COUNT_ERROR, status=400, field="group_count")
    return int(value)


def set_group_count(new_count: int) -> GroupSettings:
    """調降組數時，被移除的組別若仍有成員就拒絕並列出（組數設為 0 只在全員未分配時允許）。"""
    failure = None
    with transaction.atomic():
        _assert_group_change_allowed()
        blocking = list(
            User.objects.students()
            .filter(group_number__gt=new_count)
            .order_by("group_number", "account")
        )
        if blocking:
            by_group: dict[int, list[User]] = {}
            for student in blocking:
                by_group.setdefault(student.group_number, []).append(student)
            numbers = "、".join(str(n) for n in by_group)
            failure = UserErrorException(
                UserError(
                    f"第 {numbers} 組仍有成員，無法將組數調降為 {new_count}",
                    "請先將這些學生移到其他組或改回未分配",
                ),
                status=409,
                field="group_count",
                details=[GroupView(n, members) for n, members in by_group.items()],
            )
        else:
            settings_row = GroupSettings.load()
            settings_row.group_count = new_count
            settings_row.save()
    if failure is not None:
        raise failure
    return settings_row


# ── 老師：指派組別或改回未分配 ──────────────────────────────────────
def assign_group(account: str, raw_group: str) -> User:
    account = normalize_account(account)
    with transaction.atomic():
        _assert_group_change_allowed()
        student = User.objects.students().filter(account=account).first()
        if student is None:
            raise UserErrorException(
                UserError(f"找不到學號 {account} 的學生", "請確認學號是否正確，或先建立該學生帳號"),
                status=404,
            )
        if (raw_group or "").strip() == "":
            group_number = None
        else:
            group_number = _parse_group_number(raw_group, GroupSettings.load().group_count)
        student.group_number = group_number
        student.save(update_fields=["group_number", "updated_at"])
    return student


# ── 學生：未分配時自選組別 ──────────────────────────────────────────
def self_select_group(student: User, raw_group: str) -> int:
    """以「仍未分配才寫入」的條件式更新避免與老師指派互相覆蓋（spec「選組以處理當下的狀態為準」）。"""
    failure = None
    with transaction.atomic():
        _assert_group_change_allowed()
        group_count = GroupSettings.load().group_count
        if group_count == 0:
            raise UserErrorException(
                UserError("老師尚未開放分組", "請等老師設定組數後再選組"), status=409
            )
        group_number = _parse_group_number(raw_group, group_count)
        updated = User.objects.students().filter(
            pk=student.pk, group_number__isnull=True
        ).update(group_number=group_number)
        if not updated:
            current = User.objects.get(pk=student.pk).group_number
            failure = UserErrorException(
                UserError("你已分組，如需更換請洽老師", f"你目前在第 {current} 組"), status=409
            )
    if failure is not None:
        raise failure
    return group_number
