"""搶答活動的資料表（design D2；欄位對應 SpecKit 004 data-model 與 005 §1.1–1.2）。

- 開始活動時把題目集複製一份（`ActivityQuestion`／`ActivityQuestionPart`），之後重新匯入或清除題目集不影響活動。
- 題目每次開放是一個輪次（`QuestionRound`），送出屬於輪次；輪次可作廢，畫面、寫回與匯出只讀未作廢的輪次。
- 題目結果不另存：已結束且未作廢輪次中順位 1 的送出就是搶答成功組與答案。
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class Activity(models.Model):
    """一場搶答活動。同一時間至多一場未結束（`is_open` 唯一，結束後為 NULL）。"""

    class Phase(models.TextChoices):
        WAITING = "WAITING", "等待開放"
        ANSWERING = "ANSWERING", "作答中"
        CLOSED = "CLOSED", "已結束"
        ENDED = "ENDED", "活動結束"

    phase = models.CharField(max_length=10, choices=Phase.choices, default=Phase.WAITING)
    current_question = models.ForeignKey(
        "ActivityQuestion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    started_at = models.DateTimeField()
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    ended_at = models.DateTimeField(null=True, blank=True)
    # 寫回目標：開始活動當下的題目集來源（SpecKit 005 §1.1）
    spreadsheet_id = models.CharField(max_length=100)
    spreadsheet_title = models.TextField()
    sheet_id = models.IntegerField()
    sheet_title = models.TextField()
    source_url = models.TextField()
    is_open = models.BooleanField(null=True, default=True, unique=True)

    class Meta:
        db_table = "activities"
        constraints = [
            models.CheckConstraint(
                condition=(Q(is_open=True, ended_at__isnull=True) & ~Q(phase="ENDED"))
                | Q(is_open__isnull=True, ended_at__isnull=False, phase="ENDED"),
                name="activity_open_matches_phase",
            ),
        ]

    def __str__(self):
        return f"Activity({self.pk}, {self.phase})"

    @property
    def phase_label(self) -> str:
        return self.Phase(self.phase).label


class ActivityQuestion(models.Model):
    """活動中的一題（開始活動時從題目集複製）。"""

    class Kind(models.TextChoices):
        SINGLE = "SINGLE", "單題"
        GROUP = "GROUP", "題組"

    class Status(models.TextChoices):
        NOT_OPENED = "NOT_OPENED", "未開放"
        ANSWERING = "ANSWERING", "作答中"
        CLOSED = "CLOSED", "已結束"

    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, related_name="questions")
    position = models.PositiveSmallIntegerField()  # 1 起算
    question_key = models.CharField(max_length=12)  # 試算表標註中的題目識別
    label = models.CharField(max_length=20)  # 題號
    kind = models.CharField(max_length=6, choices=Kind.choices)
    stem_text = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NOT_OPENED)
    current_round = models.PositiveSmallIntegerField(default=0)  # 0＝未開放過

    class Meta:
        db_table = "activity_questions"
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["activity", "position"], name="activity_question_unique_position"),
            models.CheckConstraint(condition=Q(position__gte=1), name="activity_question_position_gte_1"),
        ]

    def __str__(self):
        return f"第 {self.label} 題"

    @property
    def is_group(self) -> bool:
        return self.kind == self.Kind.GROUP


class ActivityQuestionPart(models.Model):
    """題目中的一個小題（單題只有一個，part_index 0）與匯入當下的作答格位置（SpecKit 005 §1.2）。"""

    question = models.ForeignKey(ActivityQuestion, on_delete=models.CASCADE, related_name="parts")
    part_index = models.PositiveSmallIntegerField()  # 0 起算
    part_label = models.CharField(max_length=8, null=True, blank=True)  # 題組「（1）」…；單題為空
    question_text = models.TextField()
    answer_cell = models.CharField(max_length=8)

    class Meta:
        db_table = "activity_question_parts"
        ordering = ["part_index"]
        constraints = [
            models.UniqueConstraint(fields=["question", "part_index"], name="activity_part_unique_index"),
        ]

    def __str__(self):
        return f"ActivityQuestionPart({self.answer_cell})"


class QuestionRound(models.Model):
    """題目的一次開放。結束時間點開放後不再變動；每題至多一個「已結束且未作廢」的輪次。"""

    class CloseReason(models.TextChoices):
        TIME_UP = "TIME_UP", "時間到"
        MANUAL = "MANUAL", "手動結束"
        ACTIVITY_ENDED = "ACTIVITY_ENDED", "結束活動"

    question = models.ForeignKey(ActivityQuestion, on_delete=models.CASCADE, related_name="rounds")
    number = models.PositiveSmallIntegerField()  # 1 起算
    seconds = models.PositiveSmallIntegerField()
    opened_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_reason = models.CharField(max_length=14, choices=CloseReason.choices, null=True, blank=True)
    voided = models.BooleanField(default=False)

    class Meta:
        db_table = "question_rounds"
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["question", "number"], name="round_unique_number"),
            models.UniqueConstraint(
                fields=["question"],
                condition=Q(closed_at__isnull=False, voided=False),
                name="round_one_valid_closed_per_question",
            ),
            models.CheckConstraint(condition=Q(number__gte=1), name="round_number_gte_1"),
            models.CheckConstraint(condition=Q(seconds__gte=5, seconds__lte=600), name="round_seconds_range"),
            models.CheckConstraint(
                condition=Q(closed_at__isnull=True, closed_reason__isnull=True)
                | Q(closed_at__isnull=False, closed_reason__isnull=False),
                name="round_closed_has_reason",
            ),
        ]

    def __str__(self):
        return f"QuestionRound({self.question_id}#{self.number})"

    @property
    def is_closed(self) -> bool:
        return self.closed_at is not None

    @property
    def reason_label(self) -> str:
        return self.CloseReason(self.closed_reason).label if self.closed_reason else ""


class RoundParticipant(models.Model):
    """開放當下至少有 1 位成員的組別與成員數（activity-control「參與組別」）。"""

    round = models.ForeignKey(QuestionRound, on_delete=models.CASCADE, related_name="participants")
    group_number = models.PositiveSmallIntegerField()
    member_count = models.PositiveSmallIntegerField()

    class Meta:
        db_table = "round_participants"
        ordering = ["group_number"]
        constraints = [
            models.UniqueConstraint(fields=["round", "group_number"], name="participant_unique_group"),
            models.CheckConstraint(condition=Q(member_count__gte=1), name="participant_member_count_gte_1"),
        ]


class Submission(models.Model):
    """一組在一個輪次的送出。每組每輪一筆、順位不重複（design D6）。"""

    round = models.ForeignKey(QuestionRound, on_delete=models.CASCADE, related_name="submissions")
    group_number = models.PositiveSmallIntegerField()
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    received_at = models.DateTimeField()
    rank = models.PositiveSmallIntegerField()

    class Meta:
        db_table = "submissions"
        ordering = ["rank"]
        constraints = [
            models.UniqueConstraint(fields=["round", "group_number"], name="submission_one_per_group"),
            models.UniqueConstraint(fields=["round", "rank"], name="submission_unique_rank"),
            models.CheckConstraint(condition=Q(rank__gte=1), name="submission_rank_gte_1"),
        ]

    def __str__(self):
        return f"Submission(round={self.round_id}, group={self.group_number}, rank={self.rank})"


class SubmissionPart(models.Model):
    """送出中一個小題的答案（已去除前後空白）。"""

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="parts")
    part_index = models.PositiveSmallIntegerField()
    answer = models.TextField()

    class Meta:
        db_table = "submission_parts"
        ordering = ["part_index"]
        constraints = [
            models.UniqueConstraint(fields=["submission", "part_index"], name="submission_part_unique_index"),
        ]


class ActivityEvent(models.Model):
    """活動事件紀錄（activity-control「活動事件紀錄」）。不存答案內容。"""

    class Type(models.TextChoices):
        STARTED = "STARTED", "開始活動"
        QUESTION_OPENED = "QUESTION_OPENED", "開放題目"
        # 重新開放已結束的題目；detail 為「秒數;被取代的成功組號或 -」（activity-extras design D2）
        QUESTION_REOPENED = "QUESTION_REOPENED", "重新開放題目"
        QUESTION_CLOSED = "QUESTION_CLOSED", "結束題目"
        BACK_TO_WAITING = "BACK_TO_WAITING", "回到等待畫面"
        ENDED = "ENDED", "結束活動"
        # 伺服器在作答中重新啟動而取消作答；detail 為 CANCELLED 或 RESTORED（activity-extras design D5）
        RESTART_CANCELLED = "RESTART_CANCELLED", "重新啟動取消作答"

    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    type = models.CharField(max_length=20, choices=Type.choices)
    question = models.ForeignKey(
        ActivityQuestion, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    detail = models.CharField(max_length=20, blank=True, default="")  # 秒數或結束原因代碼

    class Meta:
        db_table = "activity_events"
        ordering = ["id"]

    def __str__(self):
        return f"ActivityEvent({self.type})"
