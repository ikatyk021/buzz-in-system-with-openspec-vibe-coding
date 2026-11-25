"""標註草稿、題目集與題目操作紀錄（design D11、D13、D15；SpecKit 003 data-model §1.3～§1.7）。

`QuestionSet`／`QuestionSetQuestion`／`AnswerSlot` 是與 buzzer-activity-core 的資料約定（design D13），
欄位名稱與資料表名稱對齊 SpecKit，變更前必須同步更新 design.md。
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class ImportDraft(models.Model):
    """老師正在進行的標註與讀取當下的學習單快照。每位老師最多一筆 OPEN；30 分鐘未儲存即失效。"""

    class Status(models.TextChoices):
        OPEN = "OPEN"
        CONFIRMING = "CONFIRMING"  # 確認匯入進行中（防止重複送出，design D11）
        CONFIRMED = "CONFIRMED"

    class Origin(models.TextChoices):
        IMPORT = "IMPORT"
        REIMPORT = "REIMPORT"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    origin = models.CharField(max_length=10, choices=Origin.choices, default=Origin.IMPORT)
    spreadsheet_id = models.CharField(max_length=100)
    spreadsheet_title = models.TextField()
    sheet_id = models.IntegerField()
    sheet_title = models.TextField()
    source_url = models.TextField()
    # 以下三欄是標註期間的暫存內容；確認匯入後清空（question-set spec「題目集保存的內容」）
    sheets_json = models.JSONField(default=list)
    snapshot_json = models.JSONField(default=dict)
    annotations_json = models.JSONField(default=dict)
    metadata_fingerprint = models.CharField(max_length=64)
    restored_count = models.PositiveSmallIntegerField(default=0)
    restore_warnings_json = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "import_drafts"
        constraints = [
            models.UniqueConstraint(
                fields=["user"], condition=Q(status="OPEN"), name="import_draft_one_open_per_user"
            )
        ]

    def __str__(self):
        return f"ImportDraft({self.id})"


class QuestionSet(models.Model):
    """目前題目集。系統只保留一份：主鍵固定為 1（question-set spec「只保留一份題目集」）。"""

    SINGLETON_ID = 1

    id = models.PositiveSmallIntegerField(primary_key=True, default=SINGLETON_ID, editable=False)
    spreadsheet_id = models.CharField(max_length=100)
    spreadsheet_title = models.TextField()
    sheet_id = models.IntegerField()
    sheet_title = models.TextField()
    source_url = models.TextField()
    question_count = models.PositiveSmallIntegerField()
    slot_count = models.PositiveSmallIntegerField()
    imported_at = models.DateTimeField()
    imported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    draft_id = models.UUIDField(unique=True)

    class Meta:
        db_table = "question_sets"
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="question_set_singleton"),
            models.CheckConstraint(condition=Q(sheet_id__gte=0), name="question_set_sheet_id_gte_0"),
            models.CheckConstraint(
                condition=Q(question_count__gte=1, question_count__lte=200), name="question_set_question_count"
            ),
            models.CheckConstraint(
                condition=Q(slot_count__gte=1, slot_count__lte=2000), name="question_set_slot_count"
            ),
        ]

    def __str__(self):
        return f"QuestionSet({self.spreadsheet_title}／{self.sheet_title})"


class QuestionSetQuestion(models.Model):
    """題目集中的一題，以題號識別，是搶答的單位。"""

    class Kind(models.TextChoices):
        SINGLE = "SINGLE", "單題"
        GROUP = "GROUP", "題組"

    question_set = models.ForeignKey(QuestionSet, on_delete=models.CASCADE, related_name="questions")
    position = models.PositiveSmallIntegerField()  # 1 起算
    question_key = models.CharField(max_length=12)  # 試算表標註中的題目識別
    label = models.CharField(max_length=20)  # 題號
    kind = models.CharField(max_length=6, choices=Kind.choices)
    stem_text = models.TextField(null=True, blank=True)
    stem_cell = models.CharField(max_length=8, null=True, blank=True)

    class Meta:
        db_table = "question_set_questions"
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["question_set", "position"], name="question_unique_position"),
            models.UniqueConstraint(fields=["question_set", "question_key"], name="question_unique_key"),
            models.UniqueConstraint(fields=["question_set", "label"], name="question_unique_label"),
            models.CheckConstraint(condition=Q(position__gte=1), name="question_position_gte_1"),
        ]

    def __str__(self):
        return f"第 {self.label} 題"


class AnswerSlot(models.Model):
    """題目中需要作答的一格。不含正確答案或作答格原有內容。"""

    question = models.ForeignKey(QuestionSetQuestion, on_delete=models.CASCADE, related_name="slots")
    part_index = models.PositiveSmallIntegerField()  # 0 起算；單題為 0
    part_label = models.CharField(max_length=8, null=True, blank=True)  # 題組「（1）」…；單題為空
    question_text = models.TextField()
    question_cell = models.CharField(max_length=8)
    answer_cell = models.CharField(max_length=8)  # 匯入當下的位置
    answer_had_content = models.BooleanField(default=False)

    class Meta:
        db_table = "answer_slots"
        ordering = ["part_index"]
        constraints = [
            models.UniqueConstraint(fields=["question", "part_index"], name="answer_slot_unique_part"),
        ]

    def __str__(self):
        return f"AnswerSlot({self.answer_cell})"


class QuestionEvent(models.Model):
    """題目操作紀錄（question-set spec「題目操作紀錄」）。不存授權資訊或學習單內容。"""

    class Type(models.TextChoices):
        GOOGLE_CONNECTED = "GOOGLE_CONNECTED"
        GOOGLE_DISCONNECTED = "GOOGLE_DISCONNECTED"
        IMPORTED = "IMPORTED"
        REIMPORTED = "REIMPORTED"
        CLEARED = "CLEARED"

    at = models.DateTimeField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    type = models.CharField(max_length=20, choices=Type.choices)
    spreadsheet_id = models.CharField(max_length=100, null=True, blank=True)
    sheet_title = models.TextField(null=True, blank=True)
    question_count = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        db_table = "question_events"
        ordering = ["id"]

    def __str__(self):
        return f"QuestionEvent({self.type})"
