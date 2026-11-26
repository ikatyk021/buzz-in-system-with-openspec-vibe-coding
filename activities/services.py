"""搶答活動的業務規則（activity-control、student-buzzer spec；design D3～D6、D11）。

所有「讀取目前狀態再寫入」的操作都在一個 `transaction.atomic()` 內完成。SQLite 設定為 IMMEDIATE
交易模式，交易一開始就取得寫入鎖，因此兩個請求同時操作時一定依序執行，後到者看到的是先到者完成後的
狀態（同一時間一場活動、每組每題一筆、順位不重複、每題只結束一次）。

時間到不使用背景排程：每個讀寫路徑都先呼叫到期結算（D5），結束時間記為該輪的結束時間點。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import IntegrityError, transaction

from accounts.models import User
from core.errors import UserError, UserErrorException
from questions.models import QuestionSet
from teams.models import GroupSettings

from . import clock
from .models import (
    Activity,
    ActivityEvent,
    ActivityQuestion,
    ActivityQuestionPart,
    QuestionRound,
    RoundParticipant,
    Submission,
    SubmissionPart,
)

Phase = Activity.Phase
Status = ActivityQuestion.Status
Reason = QuestionRound.CloseReason

DEFAULT_SECONDS = 60
MIN_SECONDS = 5
MAX_SECONDS = 600
MAX_ANSWER_LENGTH = 500
_SECONDS_RE = re.compile(r"[0-9]+")  # 只接受半形數字；全形或中文數字都拒絕

SECONDS_ERROR = UserError("作答秒數須為 5～600 的整數", "例如 60")
NO_QUESTION_SET = UserError("尚未匯入題目", "請先到題目管理匯入學習單")
NO_GROUPS = UserError("尚無任何組別有學生", "請先到組別管理分組")
GROUP_LOCKED = UserError("搶答作答中，請於本題結束後再調整組別")
QUESTION_SET_LOCKED = UserError("搶答活動進行中，無法變更題目集", "請先結束活動")


def group_name(number: int) -> str:
    """組名一律顯示為「第 n 組」（design D1）。"""
    return f"第 {number} 組"


def question_title(question) -> str:
    return f"第 {question.label} 題"


def _reject(message: str, hint: str = "", status: int = 409, **kwargs) -> UserErrorException:
    return UserErrorException(UserError(message, hint), status=status, **kwargs)


# ---------------------------------------------------------------- 查詢


def latest_activity() -> Activity | None:
    """目前活動＝最近一場開始的活動（design D7）。"""
    return Activity.objects.order_by("-started_at", "-id").first()


def open_activity() -> Activity | None:
    return Activity.objects.filter(is_open=True).first()


def current_round(question: ActivityQuestion) -> QuestionRound | None:
    if question.current_round == 0:
        return None
    return question.rounds.filter(number=question.current_round).first()


def valid_closed_round(question: ActivityQuestion) -> QuestionRound | None:
    """題目已結束且未作廢的輪次（activity-control「輪次與作廢」）。

    重新開放後作答中的題目，舊輪要到新一輪結束時才作廢，此時仍會回傳舊輪；
    因此讀取「有效結果」時必須先確認題目狀態為已結束（`question_result()`，activity-extras design D3）。
    """
    return question.rounds.filter(closed_at__isnull=False, voided=False).first()


def groups_with_members() -> list[tuple[int, int]]:
    """目前至少有 1 位成員的組別與人數，依組號排序（activity-control「參與組別」）。"""
    count = GroupSettings.load().group_count
    members: dict[int, int] = {}
    for number in User.objects.students().filter(group_number__gte=1, group_number__lte=count).values_list(
        "group_number", flat=True
    ):
        members[number] = members.get(number, 0) + 1
    return sorted(members.items())


@dataclass
class StartRequirements:
    question_set: QuestionSet | None
    question_count: int
    groups: list[tuple[int, int]]
    problems: list[UserError] = field(default_factory=list)


def start_requirements() -> StartRequirements:
    """開始活動的條件：題目集至少 1 題、至少 1 個組別有成員（activity-control「開始活動」）。"""
    question_set = QuestionSet.objects.first()
    question_count = question_set.questions.count() if question_set else 0
    groups = groups_with_members()
    problems = []
    if question_count == 0:
        problems.append(NO_QUESTION_SET)
    if not groups:
        problems.append(NO_GROUPS)
    return StartRequirements(question_set, question_count, groups, problems)


# ---------------------------------------------------------------- 事件與內部轉換


def _event(activity, type_, *, at, actor=None, question=None, detail=""):
    ActivityEvent.objects.create(activity=activity, at=at, actor=actor, type=type_, question=question, detail=detail)


def _close_round(activity, question, rnd, *, reason, closed_at, actor, event_at=None):
    """結束目前題目的輪次：寫入結束時間與原因，活動進入「已結束」。呼叫端必須已在交易內。

    重新開放的新一輪結束時，先把該題其他已結束且未作廢的輪次標為作廢，新一輪成為唯一有效的輪次
    （SpecKit 004 research R5；先作廢再結束，不會違反「每題至多一個已結束且未作廢的輪次」）。
    """
    question.rounds.filter(closed_at__isnull=False, voided=False).exclude(pk=rnd.pk).update(voided=True)
    rnd.closed_at = closed_at
    rnd.closed_reason = reason
    rnd.save(update_fields=["closed_at", "closed_reason"])
    question.status = Status.CLOSED
    question.save(update_fields=["status"])
    activity.phase = Phase.CLOSED
    activity.save(update_fields=["phase"])
    _event(
        activity,
        ActivityEvent.Type.QUESTION_CLOSED,
        at=event_at or closed_at,
        actor=actor,
        question=question,
        detail=reason,
    )


def _close_due_locked(activity: Activity | None, now) -> bool:
    """交易內的到期結算：作答中且已到結束時間點時以「時間到」結束，結束時間記為結束時間點。"""
    if activity is None or activity.phase != Phase.ANSWERING or activity.current_question_id is None:
        return False
    question = ActivityQuestion.objects.get(pk=activity.current_question_id)
    rnd = current_round(question)
    if rnd is None or rnd.is_closed or now < rnd.ends_at:
        return False
    _close_round(activity, question, rnd, reason=Reason.TIME_UP, closed_at=rnd.ends_at, actor=None)
    return True


def close_if_due() -> bool:
    """到期結算（design D5）。先不開交易快速檢查，只有真的到期時才開交易並重新檢查，重複呼叫是安全的。"""
    activity = Activity.objects.filter(is_open=True, phase=Phase.ANSWERING).first()
    if activity is None or activity.current_question_id is None:
        return False
    rnd = QuestionRound.objects.filter(
        question_id=activity.current_question_id, closed_at__isnull=True
    ).first()
    if rnd is None or clock.now() < rnd.ends_at:
        return False
    with transaction.atomic():
        return _close_due_locked(open_activity(), clock.now())


def _phase_hint(activity: Activity) -> str:
    """操作被拒絕時說明目前的階段與可以做的事（activity-control「活動階段與允許的操作」）。"""
    current = activity.current_question
    if activity.phase == Phase.WAITING:
        return "目前為等待開放，可選擇題目開始搶答"
    if activity.phase == Phase.ANSWERING:
        return f"目前{question_title(current)}作答中，可結束搶答或結束活動"
    if activity.phase == Phase.CLOSED:
        return f"目前{question_title(current)}已結束，可開放下一題或回到等待畫面"
    return "活動已結束，可開始新活動"


def _require_open_activity() -> Activity:
    """取得未結束的活動；沒有時依「最近一場已結束」或「從未開始」回報（老師操作用）。"""
    activity = open_activity()
    if activity is not None:
        return activity
    if latest_activity() is not None:
        raise _reject("活動已結束", "可在搶答活動頁開始新活動")
    raise _reject("目前沒有進行中的活動", "請先開始活動")


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _get_question(activity: Activity, question_id) -> ActivityQuestion:
    question = activity.questions.filter(pk=_as_int(question_id)).first() if _as_int(question_id) else None
    if question is None:
        raise _reject("找不到這個題目", "請重新整理頁面後再選擇題目", status=404)
    return question


# ---------------------------------------------------------------- 開始活動（D3）


def start_activity(teacher) -> Activity:
    with transaction.atomic():
        if Activity.objects.filter(is_open=True).exists():
            raise _reject("已有進行中的搶答活動", "請重新整理頁面，繼續目前的活動")
        requirements = start_requirements()
        if requirements.problems:
            first = requirements.problems[0]
            raise UserErrorException(first, status=409, details=requirements.problems)
        question_set = requirements.question_set
        now = clock.now()
        activity = Activity.objects.create(
            phase=Phase.WAITING,
            started_at=now,
            started_by=teacher,
            spreadsheet_id=question_set.spreadsheet_id,
            spreadsheet_title=question_set.spreadsheet_title,
            sheet_id=question_set.sheet_id,
            sheet_title=question_set.sheet_title,
            source_url=question_set.source_url,
        )
        for source in question_set.questions.order_by("position").prefetch_related("slots"):
            question = ActivityQuestion.objects.create(
                activity=activity,
                position=source.position,
                question_key=source.question_key,
                label=source.label,
                kind=source.kind,
                stem_text=source.stem_text,
            )
            ActivityQuestionPart.objects.bulk_create(
                ActivityQuestionPart(
                    question=question,
                    part_index=slot.part_index,
                    part_label=slot.part_label,
                    question_text=slot.question_text,
                    answer_cell=slot.answer_cell,
                )
                for slot in source.slots.order_by("part_index")
            )
        _event(activity, ActivityEvent.Type.STARTED, at=now, actor=teacher)
    return activity


# ---------------------------------------------------------------- 開放題目（D4）


def parse_seconds(raw) -> int:
    """作答秒數：未送出欄位時為 60；只接受半形數字組成的 5～600 整數（activity-control「作答秒數驗證」）。"""
    if raw is None:
        return DEFAULT_SECONDS
    value = str(raw)
    if not _SECONDS_RE.fullmatch(value) or not MIN_SECONDS <= int(value) <= MAX_SECONDS:
        raise UserErrorException(SECONDS_ERROR, status=400, field="seconds")
    return int(value)


@dataclass
class OpenResult:
    question: ActivityQuestion
    round: QuestionRound
    already: bool = False


NOT_CLOSED = ("只有已結束的題目可以重新開放", "未開放的題目請按「開始搶答」")
REOPEN_NOT_CONFIRMED = ("重新開放會取代本題目前的結果", "請確認後再送出")


def _answering_conflict(activity: Activity, question: ActivityQuestion) -> OpenResult:
    """作答中再開放：同一題視為成功（冪等），其他題拒絕。"""
    if activity.current_question_id == question.pk:
        return OpenResult(question, current_round(question), already=True)
    raise _reject(
        f"目前{question_title(activity.current_question)}作答中，請先結束搶答再開放其他題目",
        "按「結束搶答」後再開放下一題",
    )


def _open_round(activity, question, seconds, teacher, now, *, event_type, detail) -> QuestionRound:
    """開放與重新開放共用：建立新輪次與參與組別，活動進入作答中。呼叫端必須已在交易內。"""
    question.current_round += 1
    question.status = Status.ANSWERING
    question.save(update_fields=["current_round", "status"])
    rnd = QuestionRound.objects.create(
        question=question,
        number=question.current_round,
        seconds=seconds,
        opened_at=now,
        ends_at=now + timedelta(seconds=seconds),
        opened_by=teacher,
    )
    RoundParticipant.objects.bulk_create(
        RoundParticipant(round=rnd, group_number=number, member_count=count)
        for number, count in groups_with_members()
    )
    activity.phase = Phase.ANSWERING
    activity.current_question = question
    activity.save(update_fields=["phase", "current_question"])
    _event(activity, event_type, at=now, actor=teacher, question=question, detail=detail)
    return rnd


def open_question(teacher, question_id, raw_seconds=None) -> OpenResult:
    seconds = parse_seconds(raw_seconds)
    close_if_due()
    with transaction.atomic():
        now = clock.now()
        activity = _require_open_activity()
        _close_due_locked(activity, now)
        question = _get_question(activity, question_id)
        if activity.phase == Phase.ANSWERING:
            return _answering_conflict(activity, question)
        if question.status == Status.CLOSED:
            raise _reject(f"{question_title(question)}已結束", "如需重答請使用「重新開放」")
        # 等待開放或已結束，且題目未開放
        rnd = _open_round(
            activity, question, seconds, teacher, now, event_type=ActivityEvent.Type.QUESTION_OPENED, detail=str(seconds)
        )
    return OpenResult(question, rnd)


def winner_of(question: ActivityQuestion) -> int | None:
    """已結束題目目前有效結果的搶答成功組號；無人送出或沒有有效結果時為 None。"""
    rnd = valid_closed_round(question)
    if rnd is None:
        return None
    return rnd.submissions.filter(rank=1).values_list("group_number", flat=True).first()


def reopen_question(teacher, question_id, raw_seconds=None, confirmed=False) -> OpenResult:
    """重新開放已結束的題目（activity-control「重新開放已結束的題目」；activity-extras design D2）。

    新一輪在此建立；舊輪要到新一輪結束時才作廢（`_close_round`），因此重新啟動時刪掉新一輪即可恢復原結果。
    """
    seconds = parse_seconds(raw_seconds)
    close_if_due()
    with transaction.atomic():
        now = clock.now()
        activity = _require_open_activity()
        _close_due_locked(activity, now)
        question = _get_question(activity, question_id)
        if activity.phase == Phase.ANSWERING:
            return _answering_conflict(activity, question)
        if question.status != Status.CLOSED:
            raise _reject(*NOT_CLOSED)
        if not confirmed:
            raise _reject(*REOPEN_NOT_CONFIRMED)
        replaced = winner_of(question)
        rnd = _open_round(
            activity,
            question,
            seconds,
            teacher,
            now,
            event_type=ActivityEvent.Type.QUESTION_REOPENED,
            detail=f"{seconds};{replaced if replaced is not None else '-'}",
        )
    return OpenResult(question, rnd)


# ---------------------------------------------------------------- 結束搶答、回到等待、結束活動（D4）


def close_question(teacher, question_id) -> bool:
    """手動結束目前題目。題目已結束（含時間到或結束活動先發生）時視為成功；回傳是否由本次結束。"""
    close_if_due()
    with transaction.atomic():
        now = clock.now()
        activity = open_activity()
        if activity is None:
            # 另一個裝置的「結束活動」先處理：這一題已因此結束時，老師不應看到錯誤（「每題只結束一次」）
            latest = latest_activity()
            if latest is not None and latest.questions.filter(pk=_as_int(question_id), status=Status.CLOSED).exists():
                return False
            activity = _require_open_activity()
        _close_due_locked(activity, now)
        question = _get_question(activity, question_id)
        if question.status == Status.CLOSED:
            return False
        if activity.phase != Phase.ANSWERING or activity.current_question_id != question.pk:
            raise _reject(f"{question_title(question)}沒有在作答中，無法結束搶答", _phase_hint(activity))
        _close_round(activity, question, current_round(question), reason=Reason.MANUAL, closed_at=now, actor=teacher)
    return True


def back_to_waiting(teacher) -> bool:
    close_if_due()
    with transaction.atomic():
        now = clock.now()
        activity = _require_open_activity()
        _close_due_locked(activity, now)
        if activity.phase == Phase.WAITING:
            return False
        if activity.phase == Phase.ANSWERING:
            raise _reject(
                f"目前{question_title(activity.current_question)}作答中，無法回到等待畫面", "請先結束搶答"
            )
        activity.phase = Phase.WAITING
        activity.current_question = None
        activity.save(update_fields=["phase", "current_question"])
        _event(activity, ActivityEvent.Type.BACK_TO_WAITING, at=now, actor=teacher)
    return True


def end_activity(teacher) -> bool:
    """結束活動：作答中時先以「結束活動」結束本題並保留送出。活動已結束時視為成功。"""
    close_if_due()
    with transaction.atomic():
        now = clock.now()
        activity = open_activity()
        if activity is None:
            if latest_activity() is not None:
                return False
            raise _reject("目前沒有進行中的活動", "請先開始活動")
        _close_due_locked(activity, now)
        if activity.phase == Phase.ANSWERING:
            question = activity.current_question
            _close_round(
                activity, question, current_round(question), reason=Reason.ACTIVITY_ENDED, closed_at=now, actor=teacher
            )
        activity.phase = Phase.ENDED
        activity.ended_at = now
        activity.is_open = None
        activity.save(update_fields=["phase", "ended_at", "is_open"])
        _event(activity, ActivityEvent.Type.ENDED, at=now, actor=teacher)
    return True


# ---------------------------------------------------------------- 預選下一題（D4）


def last_opened_question(activity: Activity) -> ActivityQuestion | None:
    rnd = (
        QuestionRound.objects.filter(question__activity=activity)
        .select_related("question")
        .order_by("-opened_at", "-id")
        .first()
    )
    return rnd.question if rnd else None


def next_question(activity: Activity, questions=None) -> ActivityQuestion | None:
    """目前題目之後第一個未開放的題目，之後沒有則從頭找；全部都開放過時為 None。"""
    questions = list(questions if questions is not None else activity.questions.all())
    anchor = activity.current_question or last_opened_question(activity)
    start = anchor.position if anchor else 0
    ordered = [q for q in questions if q.position > start] + [q for q in questions if q.position <= start]
    return next((q for q in ordered if q.status == Status.NOT_OPENED), None)


# ---------------------------------------------------------------- 題目結果（D2）


@dataclass
class QuestionResult:
    question: ActivityQuestion
    round: QuestionRound | None
    submissions: list  # 依順位排序，含 parts
    participants: list

    @property
    def winner(self) -> Submission | None:
        return self.submissions[0] if self.submissions else None

    @property
    def closed_reason(self) -> str | None:
        return self.round.closed_reason if self.round else None

    @property
    def closed_at(self):
        return self.round.closed_at if self.round else None


def question_result(question: ActivityQuestion) -> QuestionResult | None:
    """已結束題目的結果：只讀未作廢的已結束輪次；題目不是已結束（含重新開放後作答中）時回傳 None。"""
    if question.status != Status.CLOSED:
        return None
    rnd = valid_closed_round(question)
    if rnd is None:
        return None
    submissions = list(rnd.submissions.select_related("student").prefetch_related("parts").order_by("rank"))
    return QuestionResult(question, rnd, submissions, list(rnd.participants.all()))


def winners_by_question(activity: Activity) -> dict[int, int | None]:
    """每個已結束題目的搶答成功組號（無人送出為 None），只讀已結束題目的有效輪次（activity-extras design D3）。"""
    result: dict[int, int | None] = {}
    rounds = QuestionRound.objects.filter(
        question__activity=activity, question__status=Status.CLOSED, closed_at__isnull=False, voided=False
    )
    for rnd in rounds:
        result[rnd.question_id] = None
    for sub in Submission.objects.filter(round__in=rounds, rank=1).select_related("round"):
        result[sub.round.question_id] = sub.group_number
    return result


# ---------------------------------------------------------------- 學生送出（D6）


def _validate_answers(question: ActivityQuestion, parts: list, answers) -> list[str]:
    if not isinstance(answers, (list, tuple)) or len(answers) != len(parts):
        raise _reject("答案格式不正確", "請重新整理頁面後再送出", status=400)
    cleaned = []
    for part, raw in zip(parts, answers):
        text = (raw if isinstance(raw, str) else "").strip()
        prefix = f"第{part.part_label}小題" if question.is_group and part.part_label else ""
        if not text:
            raise _reject(f"{prefix}答案不可為空", "請輸入內容後再送出", status=400, details={"part": part.part_index})
        if len(text) > MAX_ANSWER_LENGTH:
            raise _reject(
                f"{prefix}答案最多 {MAX_ANSWER_LENGTH} 字，目前 {len(text)} 字",
                "請精簡後再送出",
                status=400,
                details={"part": part.part_index},
            )
        cleaned.append(text)
    return cleaned


def _require_student_activity() -> Activity:
    activity = open_activity()
    if activity is not None:
        return activity
    if latest_activity() is not None:
        raise _reject("活動已結束", "感謝參與")
    raise _reject("目前沒有進行中的活動", "請等待老師開始活動")


NOT_OPEN = ("此題目目前未開放作答", "請等待老師開放題目")
ALREADY_CLOSED = ("本題搶答已結束，無法再送出答案", "請查看本題結果")
ALREADY_SUBMITTED = ("本組已送出過此題答案，每組每題只能送出一次", "送出後不可修改")


def submit_answer(student, question_id, round_number, answers) -> Submission:
    """依 design D6 的順序檢查；順位在 IMMEDIATE 交易內以「本輪已送出筆數＋1」決定。"""
    group_number = User.objects.filter(pk=student.pk).values_list("group_number", flat=True).first()
    if group_number is None:
        raise _reject("你尚未被分配到組別", "請聯絡老師")
    activity = _require_student_activity()
    question = _get_question_for_student(activity, question_id)
    parts = list(question.parts.all())
    cleaned = _validate_answers(question, parts, answers)

    close_if_due()
    try:
        with transaction.atomic():
            now = clock.now()
            activity = _require_student_activity()
            _close_due_locked(activity, now)
            question = _get_question_for_student(activity, question_id)
            if question.status == Status.CLOSED:
                raise _reject(*ALREADY_CLOSED)
            if activity.phase != Phase.ANSWERING or activity.current_question_id != question.pk:
                raise _reject(*NOT_OPEN)
            rnd = current_round(question)
            if round_number not in (None, "") and str(round_number) != str(rnd.number):
                raise _reject(*ALREADY_CLOSED)
            if rnd.submissions.filter(group_number=group_number).exists():
                raise _reject(*ALREADY_SUBMITTED)
            submission = Submission.objects.create(
                round=rnd,
                group_number=group_number,
                student=student,
                received_at=now,
                rank=rnd.submissions.count() + 1,
            )
            SubmissionPart.objects.bulk_create(
                SubmissionPart(submission=submission, part_index=part.part_index, answer=text)
                for part, text in zip(parts, cleaned)
            )
    except IntegrityError as exc:  # 唯一限制是第二道防線（design D6）
        raise _reject(*ALREADY_SUBMITTED) from exc
    return submission


def _get_question_for_student(activity: Activity, question_id) -> ActivityQuestion:
    question = activity.questions.filter(pk=_as_int(question_id)).first() if _as_int(question_id) else None
    if question is None:
        raise _reject(*NOT_OPEN)
    return question


# ---------------------------------------------------------------- 鎖定（D11）


def assert_group_change_allowed() -> None:
    """題目作答中不可變更組別或組數（group-management「題目作答中不可變更組別」）。先到期結算再判斷。"""
    close_if_due()
    if Activity.objects.filter(is_open=True, phase=Phase.ANSWERING).exists():
        raise UserErrorException(GROUP_LOCKED, status=409)


def question_set_locked() -> bool:
    return Activity.objects.filter(is_open=True).exists()
