from django.db import models
from django.db.models import Q

MAX_GROUP_COUNT = 50


class GroupSettings(models.Model):
    """全班共用的組數設定，只有一列（id 固定為 1，design D9）。"""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    group_count = models.PositiveSmallIntegerField("組數", default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="group_settings_singleton"),
            models.CheckConstraint(
                condition=Q(group_count__gte=0) & Q(group_count__lte=MAX_GROUP_COUNT),
                name="group_count_range",
            ),
        ]

    @classmethod
    def load(cls) -> "GroupSettings":
        settings_row, _ = cls.objects.get_or_create(pk=1)
        return settings_row
