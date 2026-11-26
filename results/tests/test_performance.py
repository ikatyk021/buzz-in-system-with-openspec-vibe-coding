"""SC-009：10 組 × 200 題 × 10 小題的活動，CSV 匯出與寫回預覽各在 10 秒內完成（task 7.2）。

版面：第 n 題在第 n+4 列；第 p 小題的題目格在第 2p+2 欄、作答格在第 2p+3 欄（共 204 列 × 22 欄，
在讀取上限 500 列 × 52 欄之內）。結果以 bulk_create 直接建立，避免測試本身耗時。
"""

import time
import uuid
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from activities import services
from activities.models import ActivityQuestion, QuestionRound, RoundParticipant, Submission, SubmissionPart
from activities.tests.helpers import T0, make_groups
from core.testing import create_teacher
from google_sheets.grid import to_cell_ref
from google_sheets.testing import FakeGoogleMixin
from questions.models import AnswerSlot, QuestionSet, QuestionSetQuestion
from results import writeback

from .helpers import connect_google, make_sheet

QUESTIONS, PARTS, GROUPS = 200, 10, 10
LIMIT_SECONDS = 10


class LargeActivityTests(FakeGoogleMixin, TestCase):
    def setUp(self):
        super().setUp()
        writeback.reset()
        self.addCleanup(writeback.reset)
        self.teacher = create_teacher()
        self.question_set = self.build_question_set()
        make_groups(*([1] * GROUPS))
        self.book = make_sheet(self.google, self.question_set)
        connect_google(self.google, self.teacher)
        self.activity = services.start_activity(self.teacher)
        self.close_all_with_submissions()

    def build_question_set(self):
        sid = "perf" + uuid.uuid4().hex[:16]
        qs = QuestionSet.objects.create(
            spreadsheet_id=sid, spreadsheet_title="大型學習單", sheet_id=0, sheet_title="學習單",
            source_url=f"https://docs.google.com/spreadsheets/d/{sid}/edit", question_count=QUESTIONS,
            slot_count=QUESTIONS * PARTS, imported_at=T0, imported_by=self.teacher, draft_id=uuid.uuid4(),
        )
        questions = QuestionSetQuestion.objects.bulk_create(
            QuestionSetQuestion(question_set=qs, position=n, question_key=f"q{n:03d}", label=str(n), kind="GROUP")
            for n in range(1, QUESTIONS + 1)
        )
        AnswerSlot.objects.bulk_create(
            AnswerSlot(
                question=q, part_index=p, part_label=f"（{p + 1}）", question_text=f"第 {q.position} 題小題 {p + 1}",
                question_cell=to_cell_ref(q.position + 4, 2 * p + 2), answer_cell=to_cell_ref(q.position + 4, 2 * p + 3),
            )
            for q in questions
            for p in range(PARTS)
        )
        return qs

    def close_all_with_submissions(self):
        questions = list(self.activity.questions.all())
        rounds = QuestionRound.objects.bulk_create(
            QuestionRound(question=q, number=1, seconds=60, opened_at=T0, ends_at=T0 + timedelta(seconds=60),
                          opened_by=self.teacher, closed_at=T0 + timedelta(seconds=60), closed_reason="TIME_UP")
            for q in questions
        )
        RoundParticipant.objects.bulk_create(
            RoundParticipant(round=r, group_number=g, member_count=1) for r in rounds for g in range(1, GROUPS + 1)
        )
        students = {u.group_number: u for u in User.objects.filter(role="STUDENT")}
        submissions = Submission.objects.bulk_create(
            Submission(round=r, group_number=g, student=students[g], received_at=T0 + timedelta(seconds=g), rank=g)
            for r in rounds
            for g in range(1, GROUPS + 1)
        )
        SubmissionPart.objects.bulk_create(
            SubmissionPart(submission=s, part_index=p, answer=f"第 {s.group_number} 組答案 {p + 1}")
            for s in submissions
            for p in range(PARTS)
        )
        ActivityQuestion.objects.filter(activity=self.activity).update(status="CLOSED", current_round=1)

    def test_csv_export_within_limit(self):
        client = self.client
        client.force_login(self.teacher)
        started = time.perf_counter()
        response = client.get(reverse("export_csv"))
        elapsed = time.perf_counter() - started
        self.assertEqual(response.status_code, 200)
        rows = response.content.decode("utf-8").count("\r\n") - 1
        self.assertEqual(rows, QUESTIONS * PARTS * GROUPS)
        self.assertLess(elapsed, LIMIT_SECONDS)

    def test_writeback_preview_and_confirm_within_limit(self):
        started = time.perf_counter()
        preview = writeback.preview(self.teacher)
        preview_seconds = time.perf_counter() - started
        self.assertEqual(len(preview.items), QUESTIONS * PARTS)
        self.assertLess(preview_seconds, LIMIT_SECONDS)
        started = time.perf_counter()
        outcome = writeback.confirm(self.teacher, preview.preview_id, "", [])
        confirm_seconds = time.perf_counter() - started
        self.assertEqual(outcome.written_cells, QUESTIONS * PARTS)
        self.assertEqual(self.google.calls.count("update_values"), 1)  # 單一批次
        self.assertLess(confirm_seconds, LIMIT_SECONDS)
