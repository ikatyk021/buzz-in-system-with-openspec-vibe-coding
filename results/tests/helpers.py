"""寫回與匯出測試的共用工具。

沿用 activities 的 `ActivityTestCase`（老師、題目集、各組學生、可控制的時間）。重新開放（作廢舊輪次）是
`activity-extras` 的功能，這裡以直接改資料表的方式模擬：舊輪次標為作廢、建立新輪次並回到作答中。
"""

from datetime import timedelta

from django.utils import timezone

from activities import clock, services
from activities.models import Activity, ActivityQuestion, QuestionRound, RoundParticipant
from activities.tests.helpers import ActivityTestCase, group, single  # noqa: F401  (給測試模組使用)
from google_sheets import codec
from google_sheets.crypto import TokenCipher
from google_sheets.models import GoogleConnection
from google_sheets.testing import FakeGoogleMixin, FakeSheet, FakeSpreadsheet
from results import writeback


def question_set_doc(question_set) -> dict:
    """依題目集重建試算表上的標註文件（與 change 2 確認匯入時寫入的標註相同）。"""
    questions = []
    for q in question_set.questions.order_by("position"):
        questions.append(
            {
                "key": q.question_key,
                "label": q.label,
                "labelManual": False,
                "kind": q.kind,
                "stemCell": q.stem_cell,
                "parts": [
                    {"questionCell": s.question_cell, "answerCell": s.answer_cell}
                    for s in q.slots.order_by("part_index")
                ],
            }
        )
    return {"questions": questions}


def make_sheet(google, question_set) -> FakeSpreadsheet:
    """在 FakeGoogle 放一份與題目集對應的學習單：題目文字在題目格，作答格空白，標註已附加。"""
    sheet = FakeSheet(question_set.sheet_id, question_set.sheet_title)
    sheet.set("B2", "學習單（測試用）")
    for q in question_set.questions.all():
        for s in q.slots.all():
            sheet.set(s.question_cell, s.question_text)
    book = google.add(FakeSpreadsheet(question_set.spreadsheet_id, question_set.spreadsheet_title, [sheet]))
    token = google._issue(False).access_token
    google.replace_metadata(token, book.spreadsheet_id, question_set.sheet_id, codec.encode(question_set_doc(question_set), 0))
    google.calls.clear()
    return book


def connect_google(google, user):
    """直接保存一筆 Google 連結（權杖由 FakeGoogle 發出，以 TokenCipher 加密）。"""
    tokens = google._issue(with_refresh=True)
    cipher = TokenCipher()
    now = timezone.now()
    return GoogleConnection.objects.create(
        user=user,
        google_email=google.email,
        refresh_token_enc=cipher.encrypt(tokens.refresh_token),
        access_token_enc=cipher.encrypt(tokens.access_token),
        access_token_expires_at=now + timedelta(hours=1),
        scopes=tokens.scope,
        connected_at=now,
        last_used_at=now,
    )


class ResultsTestCase(ActivityTestCase):
    def finish(self, position, *groups, answers=None, gap=1.0):
        """開放第 position 題，依序讓 groups 送出（每組間隔 gap 秒），再手動結束。

        answers：{組號: [各小題答案]}；未指定時為「第 g 組第 p 題答案」。
        """
        self.open(position)
        parts = self.q(position).parts.count()
        for g in groups:
            self.clock.advance(gap)
            texts = (answers or {}).get(g) or [f"第 {g} 組第 {position} 題答案{k + 1}" for k in range(parts)]
            self.submit(g, position, *texts)
        self.close(position)

    def simulate_reopen(self, position, seconds=60):
        """模擬 activity-extras 的重新開放：目前輪次作廢，建立新輪次並進入作答中。"""
        question = self.q(position)
        activity = question.activity
        old = services.current_round(question)
        old.voided = True
        old.save(update_fields=["voided"])
        now = clock.now()
        rnd = QuestionRound.objects.create(
            question=question,
            number=question.current_round + 1,
            seconds=seconds,
            opened_at=now,
            ends_at=now + timedelta(seconds=seconds),
            opened_by=self.teacher,
        )
        for number, count in services.groups_with_members():
            RoundParticipant.objects.create(round=rnd, group_number=number, member_count=count)
        question.current_round = rnd.number
        question.status = ActivityQuestion.Status.ANSWERING
        question.save(update_fields=["current_round", "status"])
        activity.phase = Activity.Phase.ANSWERING
        activity.current_question = question
        activity.save(update_fields=["phase", "current_question"])
        return rnd


class WritebackTestCase(FakeGoogleMixin, ResultsTestCase):
    """已連結 Google、學習單已在 FakeGoogle 上（`self.book`、`self.sheet`），預覽暫存已清空。"""

    def setUp(self):
        super().setUp()
        writeback.reset()
        self.addCleanup(writeback.reset)
        self.book = make_sheet(self.google, self.question_set)
        self.sheet = self.book.sheets[0]
        connect_google(self.google, self.teacher)

    def cells(self) -> dict:
        return dict(self.sheet.cells)

    def changed(self, before: dict) -> set[str]:
        from google_sheets.grid import to_cell_ref

        after = self.cells()
        return {to_cell_ref(*k) for k in set(before) | set(after) if before.get(k) != after.get(k)}

    def drop_row_annotations(self, row: int):
        """移除某一列上本系統的所有標註（模擬標註被移除）。"""
        self.book.metadata = [
            m for m in self.book.metadata if not (m.location_type == "ROW" and m.index == row - 1)
        ]

    def reannotate(self, doc: dict):
        """以另一份標註文件取代試算表上的標註（模擬之後重新匯入、標註改變）。"""
        token = self.google._issue(False).access_token
        self.google.replace_metadata(token, self.book.spreadsheet_id, 0, codec.encode(doc, 0))
