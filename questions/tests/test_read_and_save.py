"""讀取學習單、讀寫錯誤、帶回標註與自動儲存（tasks 4.1、4.3、4.4）。"""

from datetime import timedelta

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.testing import create_student, login_student
from google_sheets import codec
from google_sheets.errors import SheetsError
from google_sheets.gateway import MetadataEntry
from google_sheets.services import SheetsService
from google_sheets.testing import FakeSheet, FakeSpreadsheet, new_spreadsheet_id
from questions.models import ImportDraft, QuestionSet

from .helpers import QuestionTestCase, group_sample_doc, single, single_sample_doc


class ReadSheetTests(QuestionTestCase):
    """question-import spec「讀取學習單並開始標註」、google-sheets-integration spec「讀取學習單的分頁與格子」。"""

    def setUp(self):
        super().setUp()
        self.connect_google()

    def test_read_shows_grid_without_saving_questions(self):
        book = self.add_single()
        response = self.read(book)
        self.assertRedirects(response, reverse("teacher_questions"), fetch_redirect_response=False)
        page = self.page()
        self.assertContains(page, f"{book.title}／學習單")
        data = page.context["draft_payload"]
        # 使用範圍到 G15（G4「作答」），再多 2 列 2 欄
        self.assertEqual((data["grid"]["rowCount"], data["grid"]["columnCount"]), (17, 9))
        self.assertIn({"start": "C5", "end": "F5"}, data["grid"]["merges"])
        cells = {c["ref"]: c["text"] for c in data["grid"]["cells"]}
        self.assertEqual(cells["C5"], "測試題目 1：請說明虛構概念 1。")
        self.assertEqual(data["annotations"], {"questions": []})
        self.assertContains(page, 'id="annotation-draft"')
        self.assertFalse(QuestionSet.objects.exists())

    def test_tab_choice_and_replacing_draft(self):
        book = self.add_single()
        book.sheets.append(FakeSheet(7, "備用"))
        book.sheets[1].set("A1", "備用內容")
        self.read(book)
        first = self.draft()
        page = self.page()
        self.assertContains(page, '<option value="0" selected>學習單</option>', html=True)
        self.assertContains(page, '<option value="7">備用</option>', html=True)
        self.read(book, sheet_id=7)
        second = self.draft()
        self.assertEqual(second.sheet_title, "備用")
        self.assertFalse(ImportDraft.objects.filter(pk=first.pk).exists())

    def test_gid_in_link_selects_tab(self):
        book = self.add_single()
        book.sheets.append(FakeSheet(7, "備用"))
        book.sheets[1].set("B2", "x")
        self.read(link=self.link(book) + "?usp=sharing#gid=7")
        self.assertEqual(self.draft().sheet_title, "備用")

    def test_invalid_link_never_calls_google(self):
        before = len(self.google.calls)
        for link in ("", "https://docs.google.com/document/d/abcdefghijklmnopqrstuvwxyz/edit", "https://example.com"):
            response = self.read(link=link)
            self.assertContains(response, "請貼上 Google 試算表連結", status_code=400)
            self.assertContains(response, "例如 https://docs.google.com/spreadsheets/d/…", status_code=400)
        self.assertEqual(len(self.google.calls), before)
        self.assertFalse(ImportDraft.objects.exists())

    def test_link_is_kept_after_error(self):
        response = self.read(link="https://docs.google.com/spreadsheets/d/" + "x" * 30 + "/edit")
        self.assertContains(response, "找不到這份試算表", status_code=404)
        self.assertContains(response, "x" * 30, status_code=404)

    def test_sheet_errors(self):
        cases = []
        none = self.google.add(FakeSpreadsheet(new_spreadsheet_id(), "無權限", [FakeSheet(0, "學習單")], permission="none"))
        cases.append((none, 403, "你連結的 Google 帳號沒有這份試算表的檢視權限", "請確認連結，或請擁有者將試算表分享給你"))
        xlsx = self.google.add(FakeSpreadsheet(new_spreadsheet_id(), "上傳的 Excel", [FakeSheet(0, "工作表1")], native=False))
        cases.append((xlsx, 422, "這個檔案不是 Google 試算表格式（可能是上傳的 Excel 檔）", "儲存為 Google 試算表"))
        empty = self.google.add(FakeSpreadsheet(new_spreadsheet_id(), "空白", [FakeSheet(0, "學習單")]))
        cases.append((empty, 422, "這個分頁是空的", "請選擇其他分頁"))
        big = self.google.add(FakeSpreadsheet(new_spreadsheet_id(), "太大", [FakeSheet(0, "學習單")]))
        big.sheets[0].set("A620", "x")
        big.sheets[0].set("H1", "y")
        cases.append((big, 422, "這個分頁的使用範圍為 620 列 × 8 欄，超過上限 500 列 × 52 欄", "請把學習單放在範圍較小的分頁"))
        for book, status, message, hint in cases:
            response = self.read(book)
            self.assertContains(response, message, status_code=status)
            self.assertContains(response, hint, status_code=status)
        self.assertFalse(ImportDraft.objects.exists())

    def test_missing_tab_lists_choices(self):
        book = self.add_single()
        book.sheets.append(FakeSheet(7, "備用"))
        response = self.read(link=self.link(book, gid=99))
        self.assertContains(response, "找不到指定的分頁", status_code=404)
        self.assertContains(response, "請從列出的分頁中選擇", status_code=404)
        self.assertContains(response, '<option value="">請選擇分頁</option>', html=True, status_code=404)
        self.assertContains(response, '<option value="7">備用</option>', html=True, status_code=404)

    def test_temporary_errors(self):
        book = self.add_single()
        self.google.fail("get_grid", 0, "TIMEOUT")
        response = self.read(book)
        self.assertContains(response, "暫時無法連線到 Google 試算表", status_code=503)
        self.assertContains(response, "請稍後再試", status_code=503)
        self.assertNotContains(response, "TIMEOUT", status_code=503)
        self.google.fail("get_spreadsheet", 429, "RESOURCE_EXHAUSTED")
        response = self.read(book)
        self.assertContains(response, "Google 使用量暫時超過上限，請稍後再試", status_code=503)

    def test_short_lived_token_expired_is_refreshed_and_retried(self):
        book = self.add_single()
        self.google.invalidate_access_tokens()
        self.assertEqual(self.read(book).status_code, 302)
        self.assertEqual(self.google.calls.count("refresh"), 1)
        self.assertTrue(ImportDraft.objects.exists())

    def test_not_connected_cannot_read(self):
        self.client.post(reverse("google_disconnect"))
        book = self.add_single()
        response = self.read(book)
        self.assertContains(response, "請先連結 Google 帳號，才能讀取學習單", status_code=409)


class RestoreTests(QuestionTestCase):
    """question-import spec「帶回試算表上的標註」。"""

    def setUp(self):
        super().setUp()
        self.connect_google()
        self.book = self.add_single()
        self.import_doc(self.book, single_sample_doc())

    def read_again(self):
        self.read(self.book)
        return self.page()

    def test_restores_after_reading_again(self):
        page = self.read_again()
        self.assertContains(page, "已帶回上次的標註（6 題）")
        doc = page.context["draft_payload"]["annotations"]
        expected = [{**q, "label": str(i + 1)} for i, q in enumerate(single_sample_doc()["questions"])]
        self.assertEqual(doc["questions"], expected)

    def test_inserted_rows_shift_positions(self):
        self.google.insert_rows(self.book.spreadsheet_id, 0, 3, 2)
        self.book.sheets[0].set("C19", "新增的第 7 題")
        doc = self.read_again().context["draft_payload"]["annotations"]
        self.assertEqual(doc["questions"][0]["parts"][0], {"questionCell": "C7", "answerCell": "G7"})
        self.assertEqual(doc["questions"][5]["parts"][0], {"questionCell": "C17", "answerCell": "G17"})
        self.assertEqual(len(doc["questions"]), 6)

    def test_deleted_answer_column(self):
        group_book = self.add_group()
        self.import_doc(group_book, group_sample_doc())
        self.google.delete_columns(group_book.spreadsheet_id, 0, 7, 1)  # 刪除 G 欄
        self.read(group_book)
        page = self.page()
        self.assertContains(page, "已帶回上次的標註（4 題）")
        self.assertContains(page, "第 3 題的作答格已不存在，請重新指定")
        self.assertContains(page, "第 4 題的作答格已不存在，請重新指定")
        doc = page.context["draft_payload"]["annotations"]
        self.assertIsNone(doc["questions"][2]["parts"][0]["answerCell"])
        self.assertEqual(doc["questions"][0]["parts"][0], {"questionCell": "C5", "answerCell": "G5"})  # H→G

    def test_written_answer_still_restored(self):
        SheetsService().write_cells(self.teacher, self.book.spreadsheet_id, 0, [("G5", "第 2 組的答案")])
        page = self.read_again()
        self.assertContains(page, "已帶回上次的標註（6 題）")
        warnings = page.context["draft_payload"]["validation"]["warnings"]
        self.assertIn("第 1 題的作答格 G5 已有內容", [w["message"] for w in warnings])

    def test_clear_all_shows_confirmation_text(self):
        page = self.read_again()
        # 「清除所有標註重新開始」由編輯器處理；保存空文件後試算表上的標註不變
        self.assertContains(page, "data-draft")
        before = list(self.google.our_metadata(self.book.spreadsheet_id))
        self.assertEqual(self.save({"questions": []}).status_code, 200)
        self.assertEqual(self.google.our_metadata(self.book.spreadsheet_id), before)


class SaveAnnotationsTests(QuestionTestCase):
    """question-import spec「標註進度的保存與續作」、design D10。"""

    def setUp(self):
        super().setUp()
        self.connect_google()
        self.book = self.add_single()
        self.read(self.book)

    def test_save_normalizes_numbers_and_validates(self):
        doc = {"questions": [single("aaaa", "F5", "H5", "9"), single("bbbb", "C7", "G5", "x")]}
        response = self.save(doc)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["revision"], 1)
        self.assertEqual(body["annotations"]["questions"][0]["parts"][0], {"questionCell": "C5", "answerCell": "G5"})
        self.assertEqual([q["label"] for q in body["annotations"]["questions"]], ["1", "2"])
        self.assertEqual([i["code"] for i in body["validation"]["issues"]], ["CELL_ROLE_CONFLICT"])
        self.assertEqual(self.draft().revision, 1)
        self.assertEqual(self.draft().annotations_json, body["annotations"])

    def test_missing_cells_count_as_issues_for_overview(self):
        """題號總覽的「⚠」：會阻擋預覽的問題（含缺作答格）都要回報給編輯器。"""
        doc = {"questions": [single("aaaa", "C5", "G5"), single("bbbb", "C7", None), single("cccc", "C9", "G9")]}
        issues = self.save(doc).json()["validation"]["issues"]
        self.assertEqual([(i["code"], i["questionKey"]) for i in issues], [("MISSING_ANSWER_CELL", "bbbb")])
        self.assertEqual(issues[0]["message"], "第 2 題缺少作答格")

    def test_revision_conflict(self):
        self.assertEqual(self.save({"questions": [single("aaaa", "C5", "G5")]}).status_code, 200)
        response = self.save({"questions": []}, revision=0)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["message"], "此學習單已在其他視窗修改")
        self.assertEqual(response.json()["error"]["hint"], "請重新載入以取得最新的標註")
        self.assertEqual(len(self.draft().annotations_json["questions"]), 1)

    def test_bad_format_is_not_saved(self):
        for doc in (
            {"questions": [single("aaaa", "c5", None)]},
            {"questions": [single("aaaa", "C99", None)]},
            {"questions": [single(f"k{n:04d}", None, None) for n in range(201)]},
            "not a doc",
        ):
            self.assertEqual(self.save(doc).status_code, 400)
        response = self.client.post(
            reverse("question_draft_annotations", args=[self.draft().id]), data="{", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.draft().revision, 0)

    def test_resume_within_30_minutes(self):
        self.save(single_sample_doc())
        ImportDraft.objects.update(expires_at=timezone.now() + timedelta(minutes=10))
        page = self.page()
        self.assertEqual(len(page.context["draft_payload"]["annotations"]["questions"]), 6)

    def test_expired_after_30_minutes(self):
        self.save(single_sample_doc())
        draft = self.draft()
        ImportDraft.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        response = self.save({"questions": []}, draft=draft, revision=1)
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json()["error"]["message"], "標註進度已超過 30 分鐘未儲存而失效")
        page = self.page()
        self.assertIsNone(page.context["draft"])
        self.assertFalse(ImportDraft.objects.exists())  # 過期草稿與其暫存內容被刪除

    def test_save_extends_expiry(self):
        ImportDraft.objects.update(expires_at=timezone.now() + timedelta(minutes=1))
        self.save({"questions": []})
        self.assertGreater(self.draft().expires_at, timezone.now() + timedelta(minutes=29))

    def test_other_users_draft_not_found(self):
        create_student()
        student = Client(HTTP_HOST="localhost:8000")
        login_student(student)
        response = self.save({"questions": []}, client=student, draft=self.draft())
        self.assertContains(response, "此功能僅限老師使用", status_code=403)
        self.assertEqual(self.draft().revision, 0)


class SheetsServiceForWritebackTests(QuestionTestCase):
    """google-sheets-integration spec「依標註定位作答格」「寫入指定格子」「試算表上的標註」。"""

    def setUp(self):
        super().setUp()
        self.connect_google()
        self.book = self.add_single()
        self.sid = self.book.spreadsheet_id
        self.import_doc(self.book, single_sample_doc())
        self.service = SheetsService()

    def test_locate_after_inserting_rows(self):
        self.google.insert_rows(self.sid, 0, 3, 2)
        result = self.service.locate_answer_cells(self.teacher, self.sid, 0, [("q001", 0), ("q006", 0)])
        self.assertEqual([(r.status, r.cell) for r in result], [(codec.FOUND, "G7"), (codec.FOUND, "G17")])

    def test_locate_not_found_when_column_deleted(self):
        self.google.delete_columns(self.sid, 0, 7, 1)
        result = self.service.locate_answer_cells(self.teacher, self.sid, 0, [("q003", 0)])
        self.assertEqual(result[0], codec.SlotLocation("q003", 0, codec.NOT_FOUND, None))

    def test_write_only_given_cells_even_after_rename(self):
        self.book.sheets[0].title = "學習單（改名）"
        before = dict(self.book.sheets[0].cells)
        self.service.write_cells(self.teacher, self.sid, 0, [("G7", "答案 A"), ("H9", "答案 B")])
        after = dict(self.book.sheets[0].cells)
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        self.assertEqual(changed, {(7, 7), (9, 8)})
        with self.assertRaises(SheetsError) as ctx:
            self.service.write_cells(self.teacher, self.sid, 0, [("G7", "x"), ("bad", "y")])
        self.assertEqual(ctx.exception.code, "CELL_REF_INVALID")
        self.assertEqual(self.book.sheets[0].text("G7"), "答案 A")

    def test_foreign_annotations_untouched(self):
        foreign = MetadataEntry("qimport.set", '{"v":1,"qs":[{"q":"spk1","n":"1","m":0,"k":"S","np":1,"s":0}]}', "SHEET", 0)
        self.google.add_foreign_metadata(self.sid, foreign)
        self.read(self.book)
        self.assertContains(self.page(), "已帶回上次的標註（6 題）")
        self.assertEqual(self.save(single_sample_doc()).status_code, 200)
        self.confirm()
        self.assertEqual(len([m for m in self.book.metadata if m.project == "speckit"]), 1)

    def test_failed_replace_keeps_old_annotations(self):
        before = [(m.key, m.value, m.index) for m in self.google.our_metadata(self.sid)]
        self.read(self.book)
        self.save({"questions": [single("zzzz", "C5", "G5")]})
        self.google.fail("replace_metadata", 0, "TIMEOUT")
        response = self.confirm()
        page = self.client.get(response["Location"])
        self.assertContains(page, "暫時無法連線到 Google 試算表")
        self.assertEqual([(m.key, m.value, m.index) for m in self.google.our_metadata(self.sid)], before)
