"""預覽、確認匯入與題目集（tasks 5.1～5.5；question-import、question-set spec）。"""

import json
import uuid
from unittest import mock

from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.errors import UserError
from core.testing import create_student, create_teacher, login_student
from google_sheets.models import GoogleConnection
from questions.models import AnswerSlot, ImportDraft, QuestionEvent, QuestionSet, QuestionSetQuestion

from .helpers import QuestionTestCase, group, group_sample_doc, single, single_sample_doc


class ModelConstraintTests(TestCase):
    """design D13 的資料約定：單例與唯一限制。"""

    def setUp(self):
        self.teacher = create_teacher()

    def make_set(self, **kwargs):
        values = dict(
            spreadsheet_id="s" * 30, spreadsheet_title="t", sheet_id=0, sheet_title="學習單",
            source_url="https://docs.google.com/spreadsheets/d/x", question_count=1, slot_count=1,
            imported_at=timezone.now(), imported_by=self.teacher, draft_id=uuid.uuid4(),
        )
        values.update(kwargs)
        return QuestionSet.objects.create(**values)

    def test_singleton(self):
        self.make_set()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_set()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_set(id=2)

    def test_unique_question_fields(self):
        qs = self.make_set()
        QuestionSetQuestion.objects.create(question_set=qs, position=1, question_key="aaaa", label="1", kind="SINGLE")
        for kwargs in (
            {"position": 1, "question_key": "bbbb", "label": "2"},
            {"position": 2, "question_key": "aaaa", "label": "2"},
            {"position": 2, "question_key": "bbbb", "label": "1"},
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                QuestionSetQuestion.objects.create(question_set=qs, kind="SINGLE", **kwargs)
        q = QuestionSetQuestion.objects.get()
        AnswerSlot.objects.create(question=q, part_index=0, question_text="x", question_cell="C5", answer_cell="G5")
        with self.assertRaises(IntegrityError), transaction.atomic():
            AnswerSlot.objects.create(question=q, part_index=0, question_text="x", question_cell="C6", answer_cell="G6")


class PreviewTests(QuestionTestCase):
    """question-import spec「預覽匯入」。"""

    def setUp(self):
        super().setUp()
        self.connect_google()
        self.book = self.add_single()
        self.read(self.book)

    def test_incomplete_questions_block_preview(self):
        doc = single_sample_doc()
        doc["questions"][3]["parts"][0]["answerCell"] = None
        self.save(doc)
        response = self.preview()
        self.assertContains(response, "標註尚未完成或有錯誤（共 1 項）", status_code=422)
        self.assertContains(response, "第 4 題缺少作答格（請點選該題的作答格）", status_code=422)
        self.assertNotContains(response, "確認匯入", status_code=422)
        self.assertContains(response, 'id="annotation-draft"', status_code=422)

    def test_preview_lists_everything(self):
        self.save(single_sample_doc())
        response = self.preview()
        self.assertContains(response, "預覽匯入")
        self.assertContains(response, f"{self.book.title}／學習單")
        self.assertContains(response, "共 6 題、6 個作答格")
        self.assertContains(response, "題目格 學習單!C5・作答格 學習單!G5")
        self.assertContains(response, "測試題目 6：請說明虛構概念 6。")
        self.assertContains(response, "確認匯入</button>")
        self.assertContains(response, "返回修改")
        self.assertNotContains(response, "確認匯入後將取代目前的題目集")

    def test_preview_warns_about_replacement(self):
        self.save(single_sample_doc())
        self.confirm()
        group_book = self.add_group()
        self.read(group_book)
        self.save(group_sample_doc())
        response = self.preview()
        self.assertContains(response, "共 4 題、6 個作答格")
        self.assertContains(response, f"確認匯入後將取代目前的題目集（{self.book.title}／學習單，6 題）")

    def test_group_preview(self):
        group_book = self.add_group()
        self.read(group_book)
        doc = group_sample_doc()
        doc["questions"][0]["stemCell"] = "B2"
        self.save(doc)
        response = self.preview()
        self.assertContains(response, "第 1 題 <span class=\"text-sm\">（題組）</span>", html=False)
        self.assertContains(response, "共同題幹（學習單!B2）：第二單元學習單（測試用）")
        self.assertContains(response, "（2）")


class ConfirmTests(QuestionTestCase):
    """question-import spec「確認匯入」、question-set spec「只保留一份題目集」「題目集保存的內容」。"""

    def setUp(self):
        super().setUp()
        self.connect_google()
        self.book = self.add_single()

    def test_confirm_saves_exactly_the_preview(self):
        before = {k: v for k, v in self.book.sheets[0].cells.items()}
        response = self.import_doc(self.book, single_sample_doc())
        page = self.client.get(response["Location"])
        self.assertContains(page, "已匯入 6 題")
        qs = QuestionSet.objects.get()
        self.assertEqual(
            (qs.spreadsheet_id, qs.spreadsheet_title, qs.sheet_id, qs.sheet_title, qs.question_count, qs.slot_count),
            (self.book.spreadsheet_id, self.book.title, 0, "學習單", 6, 6),
        )
        self.assertEqual(qs.source_url, self.link(self.book))
        self.assertEqual(qs.imported_by, self.teacher)
        questions = list(qs.questions.all())
        self.assertEqual([q.position for q in questions], [1, 2, 3, 4, 5, 6])
        self.assertEqual([q.label for q in questions], ["1", "2", "3", "4", "5", "6"])
        slot = questions[2].slots.get()
        self.assertEqual(
            (slot.part_index, slot.part_label, slot.question_text, slot.question_cell, slot.answer_cell, slot.answer_had_content),
            (0, None, "測試題目 3：請說明虛構概念 3。", "C9", "G9", False),
        )
        self.assertEqual(self.book.sheets[0].cells, before)  # 學習單內容沒有改變
        self.assertEqual(len(self.google.our_metadata(self.book.spreadsheet_id)), 1 + 6 + 2)
        draft = ImportDraft.objects.get()
        self.assertEqual((draft.status, draft.snapshot_json, draft.annotations_json), ("CONFIRMED", {}, {}))
        self.assertEqual(QuestionEvent.objects.filter(type="IMPORTED").get().question_count, 6)

    def test_group_set_content(self):
        group_book = self.add_group()
        doc = group_sample_doc()
        doc["questions"][0]["stemCell"] = "B2"
        self.import_doc(group_book, doc)
        q1 = QuestionSet.objects.get().questions.first()
        self.assertEqual((q1.kind, q1.stem_text, q1.stem_cell), ("GROUP", "第二單元學習單（測試用）", "B2"))
        self.assertEqual([(s.part_index, s.part_label, s.answer_cell) for s in q1.slots.all()], [(0, "（1）", "H5"), (1, "（2）", "H6")])

    def test_answer_content_is_not_stored(self):
        self.book.sheets[0].set("G5", "範例答案")
        self.import_doc(self.book, single_sample_doc())
        self.assertTrue(AnswerSlot.objects.get(answer_cell="G5").answer_had_content)
        dumped = json.dumps(list(ImportDraft.objects.values()), default=str, ensure_ascii=False) + json.dumps(
            list(AnswerSlot.objects.values()), default=str, ensure_ascii=False
        ) + json.dumps(list(QuestionSetQuestion.objects.values()), default=str, ensure_ascii=False)
        self.assertNotIn("範例答案", dumped)

    def test_sheet_changed_during_annotation(self):
        changes = {
            "改了題目格文字": lambda book: book.sheets[0].set("C5", "被別人改掉的題目"),
            "插入列": lambda book: self.google.insert_rows(book.spreadsheet_id, 0, 1, 1),
            "取消合併儲存格": lambda book: book.sheets[0].merges.pop(0),
        }
        for name, change in changes.items():
            with self.subTest(name):
                book = self.add_single()
                self.read(book)
                self.save(single_sample_doc())
                change(book)
                response = self.confirm()
                page = self.client.get(response["Location"])
                self.assertContains(page, "學習單在標註期間被修改")
                self.assertContains(page, "請重新讀取並確認標註")
                self.assertFalse(QuestionSet.objects.exists())
                self.assertEqual(self.google.our_metadata(book.spreadsheet_id), [])
                self.assertEqual(self.draft().status, "OPEN")

    def test_view_only_permission(self):
        self.book.permission = "view"
        self.read(self.book)
        self.save(single_sample_doc())
        response = self.confirm()
        page = self.client.get(response["Location"])
        self.assertContains(page, "你連結的 Google 帳號沒有這份試算表的編輯權限，無法保存標註")
        self.assertContains(page, "請擁有者將你設為「編輯者」後再確認匯入")
        self.assertFalse(QuestionSet.objects.exists())
        self.assertEqual(len(self.draft().annotations_json["questions"]), 6)

    def test_annotation_write_timeout(self):
        self.read(self.book)
        self.save(single_sample_doc())
        self.google.fail("replace_metadata", 0, "TIMEOUT")
        page = self.client.get(self.confirm()["Location"])
        self.assertContains(page, "暫時無法連線到 Google 試算表")
        self.assertFalse(QuestionSet.objects.exists())
        self.assertEqual(self.draft().status, "OPEN")

    def test_double_confirm_applies_once(self):
        self.read(self.book)
        self.save(single_sample_doc())
        draft = self.draft()
        self.confirm(draft)
        response = self.confirm(draft)
        self.assertContains(self.client.get(response["Location"]), "已匯入 6 題")
        self.assertEqual(QuestionSetQuestion.objects.count(), 6)
        self.assertEqual(self.google.calls.count("replace_metadata"), 1)
        self.assertEqual(QuestionEvent.objects.filter(type="IMPORTED").count(), 1)

    def test_confirm_in_progress(self):
        self.read(self.book)
        self.save(single_sample_doc())
        ImportDraft.objects.update(status="CONFIRMING")
        page = self.client.get(self.confirm(ImportDraft.objects.get())["Location"])
        self.assertContains(page, "匯入進行中，請稍候")
        self.assertEqual(self.google.calls.count("replace_metadata"), 0)

    def test_incomplete_confirm_is_rejected(self):
        self.read(self.book)
        self.save({"questions": [single("aaaa", "C5", None)]})
        page = self.client.get(self.confirm()["Location"])
        self.assertContains(page, "標註尚未完成或有錯誤（共 1 項）")
        self.assertContains(page, "第 1 題缺少作答格")
        self.assertFalse(QuestionSet.objects.exists())

    def test_replacing_and_going_back(self):
        self.import_doc(self.book, single_sample_doc())
        group_book = self.add_group()
        self.read(group_book)
        self.save(group_sample_doc())
        self.preview()
        self.assertEqual(QuestionSet.objects.get().question_count, 6)  # 返回修改／離開都不變
        self.confirm()
        qs = QuestionSet.objects.get()
        self.assertEqual((qs.question_count, qs.slot_count), (4, 6))
        self.assertEqual(QuestionSetQuestion.objects.count(), 4)


class QuestionSetTests(QuestionTestCase):
    """question-set spec「檢視目前題目集」「重新匯入」「清除題目集」「題目操作紀錄」。"""

    def setUp(self):
        super().setUp()
        self.connect_google()
        self.book = self.add_single()

    def test_empty_and_imported_views(self):
        self.assertContains(self.page(), "尚未匯入任何題目，請貼上學習單連結開始匯入")
        self.import_doc(self.book, single_sample_doc())
        page = self.page()
        self.assertContains(page, f"{self.book.title}／學習單・共 6 題、6 個作答格")
        self.assertContains(page, "匯入時間：")
        self.assertContains(page, "題目格 學習單!C15・作答格 學習單!G15")
        self.assertContains(page, "重新匯入</button>")
        self.assertContains(page, "確定要清除目前的題目集嗎？試算表上的標註會保留，之後匯入可帶回。")

    def test_reimport_restores_and_keeps_set_until_confirm(self):
        self.import_doc(self.book, single_sample_doc())
        self.book.sheets[0].title = "改名後的分頁"
        response = self.client.post(reverse("question_set_reimport"))
        page = self.client.get(response["Location"])
        self.assertContains(page, "已帶回上次的標註（6 題）")
        self.assertEqual(self.draft().sheet_title, "改名後的分頁")
        self.assertEqual(QuestionSet.objects.get().sheet_title, "學習單")
        self.confirm()
        self.assertEqual(QuestionEvent.objects.last().type, "REIMPORTED")

    def test_reimport_disabled_without_google(self):
        self.import_doc(self.book, single_sample_doc())
        GoogleConnection.objects.all().delete()
        self.assertRegex(self.page().content.decode(), r"<button[^>]*disabled>重新匯入</button>")
        page = self.client.get(self.client.post(reverse("question_set_reimport"))["Location"])
        self.assertContains(page, "請先連結 Google 帳號，才能讀取學習單")

    def test_clear_keeps_sheet_annotations(self):
        self.import_doc(self.book, single_sample_doc())
        before = list(self.google.our_metadata(self.book.spreadsheet_id))
        page = self.client.get(self.client.post(reverse("question_set_clear"))["Location"])
        self.assertContains(page, "已清除題目集")
        self.assertContains(page, "尚未匯入任何題目，請貼上學習單連結開始匯入")
        self.assertFalse(QuestionSet.objects.exists())
        self.assertFalse(AnswerSlot.objects.exists())
        self.assertEqual(self.google.our_metadata(self.book.spreadsheet_id), before)
        cleared = QuestionEvent.objects.get(type="CLEARED")
        self.assertEqual((cleared.spreadsheet_id, cleared.question_count), (self.book.spreadsheet_id, 6))
        self.read(self.book)
        self.assertContains(self.page(), "已帶回上次的標註（6 題）")

    def test_events_have_no_tokens_or_text(self):
        self.import_doc(self.book, single_sample_doc())
        dumped = json.dumps(list(QuestionEvent.objects.values()), default=str, ensure_ascii=False)
        for secret in self.google.issued_secrets:
            self.assertNotIn(secret, dumped)
        self.assertNotIn("測試題目", dumped)
        self.assertEqual(list(QuestionEvent.objects.values_list("type", flat=True)), ["GOOGLE_CONNECTED", "IMPORTED"])

    def test_lock_hook_blocks_changes(self):
        self.import_doc(self.book, single_sample_doc())
        lock = UserError("搶答活動進行中，無法變更題目集", "請先結束活動")
        with mock.patch("questions.services.question_set_lock_error", return_value=lock):
            page = self.client.get(self.client.post(reverse("question_set_clear"))["Location"])
            self.assertContains(page, "搶答活動進行中，無法變更題目集")
            page = self.client.get(self.client.post(reverse("question_set_reimport"))["Location"])
            self.assertContains(page, "搶答活動進行中，無法變更題目集")
        self.assertTrue(QuestionSet.objects.exists())


class StudentAccessTests(QuestionTestCase):
    """question-set spec「題目管理功能只限老師使用」（task 5.5）。"""

    def test_students_are_rejected_everywhere(self):
        self.connect_google()
        book = self.add_single()
        self.import_doc(book, single_sample_doc())
        self.read(book)
        draft = self.draft()
        create_student()
        student = Client(HTTP_HOST="localhost:8000")
        login_student(student)
        anonymous = Client(HTTP_HOST="localhost:8000")
        requests = [
            ("get", reverse("teacher_questions"), {}),
            ("post", reverse("question_read"), {"link": self.link(book)}),
            ("post", reverse("question_draft_annotations", args=[draft.id]), {}),
            ("get", reverse("question_draft_preview", args=[draft.id]), {}),
            ("post", reverse("question_draft_confirm", args=[draft.id]), {}),
            ("post", reverse("question_set_reimport"), {}),
            ("post", reverse("question_set_clear"), {}),
            ("post", reverse("google_connect"), {}),
            ("get", reverse("google_callback"), {"state": "x", "code": "y"}),
            ("post", reverse("google_disconnect"), {}),
        ]
        for method, url, data in requests:
            response = getattr(student, method)(url, data)
            self.assertContains(response, "此功能僅限老師使用", status_code=403, msg_prefix=url)
            response = getattr(anonymous, method)(url, data)
            self.assertRedirects(response, reverse("login"), fetch_redirect_response=False, msg_prefix=url)
        self.assertEqual(QuestionSetQuestion.objects.count(), 6)
        self.assertEqual(self.draft().pk, draft.pk)
        self.assertEqual(self.draft().revision, 0)
        self.assertTrue(GoogleConnection.objects.exists())
