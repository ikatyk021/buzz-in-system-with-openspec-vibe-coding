"""資料模型的唯一限制（tasks 3.1、design D2）。每個限制都直接以資料庫觸發。"""

from datetime import timedelta

from django.db import IntegrityError, transaction

from activities.models import (
    Activity,
    ActivityQuestion,
    QuestionRound,
    RoundParticipant,
    Submission,
)

from .helpers import T0, ActivityTestCase


class ConstraintTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.activity = self.start()
        self.question = self.q(1)

    def assert_integrity_error(self, create):
        with self.assertRaises(IntegrityError), transaction.atomic():
            create()

    def make_round(self, number=1, **kwargs):
        defaults = dict(
            question=self.question,
            number=number,
            seconds=60,
            opened_at=T0,
            ends_at=T0 + timedelta(seconds=60),
            opened_by=self.teacher,
        )
        defaults.update(kwargs)
        return QuestionRound.objects.create(**defaults)

    def test_only_one_open_activity(self):
        self.assert_integrity_error(
            lambda: Activity.objects.create(
                started_at=T0,
                started_by=self.teacher,
                spreadsheet_id="x",
                spreadsheet_title="x",
                sheet_id=0,
                sheet_title="x",
                source_url="x",
            )
        )

    def test_ended_activities_do_not_block_each_other(self):
        Activity.objects.filter(pk=self.activity.pk).update(phase="ENDED", is_open=None, ended_at=T0)
        for _ in range(2):
            Activity.objects.create(
                phase="ENDED", is_open=None, ended_at=T0, started_at=T0, started_by=self.teacher,
                spreadsheet_id="x", spreadsheet_title="x", sheet_id=0, sheet_title="x", source_url="x",
            )
        self.assertEqual(Activity.objects.count(), 3)

    def test_open_flag_must_match_phase(self):
        self.assert_integrity_error(lambda: Activity.objects.filter(pk=self.activity.pk).update(phase="ENDED"))

    def test_question_position_unique_within_activity(self):
        self.assert_integrity_error(
            lambda: ActivityQuestion.objects.create(
                activity=self.activity, position=1, question_key="dup", label="99", kind="SINGLE"
            )
        )

    def test_round_number_unique_per_question(self):
        self.make_round(1)
        self.assert_integrity_error(lambda: self.make_round(1))

    def test_at_most_one_valid_closed_round_per_question(self):
        self.make_round(1, closed_at=T0, closed_reason="MANUAL")
        self.assert_integrity_error(lambda: self.make_round(2, closed_at=T0, closed_reason="TIME_UP"))
        # 作廢的輪次不受限制
        self.make_round(3, closed_at=T0, closed_reason="TIME_UP", voided=True)

    def test_round_seconds_range_and_reason(self):
        self.assert_integrity_error(lambda: self.make_round(1, seconds=4))
        self.assert_integrity_error(lambda: self.make_round(1, seconds=601))
        self.assert_integrity_error(lambda: self.make_round(1, closed_at=T0))

    def test_participant_unique_group(self):
        rnd = self.make_round()
        RoundParticipant.objects.create(round=rnd, group_number=1, member_count=1)
        self.assert_integrity_error(lambda: RoundParticipant.objects.create(round=rnd, group_number=1, member_count=2))

    def test_submission_one_per_group_and_unique_rank(self):
        rnd = self.make_round()
        Submission.objects.create(round=rnd, group_number=1, student=self.student(1), received_at=T0, rank=1)
        self.assert_integrity_error(
            lambda: Submission.objects.create(round=rnd, group_number=1, student=self.student(1), received_at=T0, rank=2)
        )
        self.assert_integrity_error(
            lambda: Submission.objects.create(round=rnd, group_number=2, student=self.student(2), received_at=T0, rank=1)
        )
