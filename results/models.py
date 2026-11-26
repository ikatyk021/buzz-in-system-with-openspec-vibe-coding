"""寫回與匯出紀錄（answer-writeback「寫回紀錄」、result-export「匯出紀錄」；design D9）。

只記錄計數與錯誤代碼，不存答案、試算表內容或 Google 授權資訊。沒有畫面。
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class ExportEvent(models.Model):
    class Type(models.TextChoices):
        WRITEBACK_SUCCEEDED = "WRITEBACK_SUCCEEDED", "寫回成功"
        WRITEBACK_FAILED = "WRITEBACK_FAILED", "寫回失敗"
        CSV_EXPORTED = "CSV_EXPORTED", "匯出 CSV"

    at = models.DateTimeField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    activity = models.ForeignKey("activities.Activity", on_delete=models.CASCADE, related_name="+")
    type = models.CharField(max_length=20, choices=Type.choices)
    spreadsheet_id = models.CharField(max_length=100, null=True, blank=True)  # 寫回才有
    written = models.PositiveIntegerField(default=0)
    overwritten = models.PositiveIntegerField(default=0)
    skipped = models.PositiveIntegerField(default=0)
    rows = models.PositiveIntegerField(default=0)  # CSV 資料列數（不含標題列）
    failure_code = models.CharField(max_length=40, null=True, blank=True)  # 寫回失敗才有

    class Meta:
        db_table = "export_events"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(type="WRITEBACK_FAILED", failure_code__isnull=False)
                | (~Q(type="WRITEBACK_FAILED") & Q(failure_code__isnull=True)),
                name="export_event_failure_code_only_on_failure",
            ),
        ]

    def __str__(self):
        return f"ExportEvent({self.type})"
