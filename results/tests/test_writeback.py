"""寫回服務（answer-writeback spec；tasks 5.1～5.6）。以 FakeGoogle 取代 Google，不連網。

預設題目集：6 題單題，第 n 題的題目格 C(n+4)、作答格 G(n+4)；4 組各 1 人。
"""

from datetime import timedelta

from django.test import SimpleTestCase, override_settings

from activities import services
from google_sheets import codec
from google_sheets.errors import SheetsError
from google_sheets.models import GoogleConnection
from google_sheets.testing import FakeSheet, area_of
from results import writeback
from results.errors import WritebackError, from_sheets_error
from results.models import ExportEvent
from results.writeback import DUPLICATED, EMPTY, MISSING, OVERWRITE, SAME

from .helpers import WritebackTestCase, group, question_set_doc, single

ANSWER = "第 {g} 組第 {p} 題答案1"


class Base(WritebackTestCase):
    def preview(self):
        return writeback.preview(self.teacher)

    def confirm(self, p, mode="", fallback=()):
        return writeback.confirm(self.teacher, p.preview_id, mode, list(fallback))

    def error(self, fn, *args, **kwargs) -> WritebackError:
        with self.assertRaises(WritebackError) as ctx:
            fn(*args, **kwargs)
        return ctx.exception

    def four_winners(self):
        """第 1～4 題分別由第 1～4 組搶答成功、第 5 題無人送出、第 6 題未開放。"""
        self.start()
        for n in range(1, 5):
            self.finish(n, n)
        self.finish(5)

    def item(self, p, title):
        return next(i for i in p.items if i.title == title)


# ====================================================================== 錯誤文字（5.1）


class ErrorTextTests(SimpleTestCase):
    def test_codes(self):
        cases = {
            "NO_ACTIVITY_RESULTS": (404, "尚無搶答活動結果可寫回或匯出", "請先開始活動並完成至少一題"),
            "NOTHING_TO_WRITE": (409, "本場活動沒有搶答成功的答案可寫回", "可先匯出 CSV 保存結果"),
            "PREVIEW_EXPIRED": (410, "預覽已失效", "請重新預覽"),
            "IN_PROGRESS": (409, "寫回進行中，請稍候", "完成後會顯示寫回結果"),
            "OVERWRITE_REQUIRED": (
                400,
                "有作答格已有內容，請選擇「全部覆蓋」或「略過已有內容的格子」",
                "選擇覆蓋選項後再按「確認寫回」",
            ),
            "INVALID_FALLBACK": (400, "勾選的「寫入匯入時的位置」不正確", "請重新預覽後再勾選"),
        }
        for code, (status, message, hint) in cases.items():
            with self.subTest(code=code):
                err = WritebackError(code)
                self.assertEqual((err.status, err.error.message, err.error.hint), (status, message, hint))

    def test_google_errors_are_rewritten(self):
        cases = {
            "GOOGLE_NOT_CONNECTED": ("請先連結 Google 帳號", "請到「題目管理」按「連結 Google 帳號」", True),
            "GOOGLE_AUTH_EXPIRED": ("Google 帳號授權已失效，請重新連結 Google 帳號", "請到「題目管理」重新連結", True),
            "SHEET_NOT_FOUND": (
                "找不到這份試算表，可能已被刪除或移除共用",
                "請確認「期中複習」仍存在並分享給你連結的 Google 帳號",
                False,
            ),
            "SHEET_TAB_NOT_FOUND": (
                "找不到學習單分頁「學習單」，請確認分頁是否被刪除",
                "分頁被刪除時無法寫回，可改用「匯出結果 CSV」",
                False,
            ),
            "SHEET_NO_EDIT_PERMISSION": (
                "你連結的 Google 帳號沒有這份試算表的編輯權限",
                "請試算表擁有者將你設為編輯者；試算表未被修改",
                False,
            ),
            "GOOGLE_UNAVAILABLE": ("暫時無法連線到 Google 試算表，請稍後再試", "可稍後再按「確認寫回」重試", False),
            "GOOGLE_RATE_LIMITED": (
                "暫時無法連線到 Google 試算表，請稍後再試",
                "Google 使用量暫時超過上限，請稍後重試",
                False,
            ),
            "SHEET_FORBIDDEN": (
                "你連結的 Google 帳號沒有這份試算表的檢視權限",
                "請確認連結，或請擁有者將試算表分享給你",
                False,
            ),
            "GOOGLE_NOT_CONFIGURED": ("系統尚未設定 Google 試算表串接", "請聯絡系統管理者", False),
        }
        for code, (message, hint, link) in cases.items():
            with self.subTest(code=code):
                err = from_sheets_error(SheetsError(code), spreadsheet_title="期中複習", sheet_title="學習單",
                                        confirming=True)
                self.assertEqual((err.error.message, err.error.hint, err.google_link), (message, hint, link))
                self.assertTrue(err.keep_preview)


# ====================================================================== 預覽（5.2）


class PreviewTests(Base):
    def test_lists_items_and_skipped_questions(self):
        """「預覽列出寫入與不寫入的題目」。"""
        self.four_winners()
        p = self.preview()
        self.assertEqual(p.target_text, "期中複習／學習單")
        self.assertEqual(
            [(i.title, i.cell, i.status, i.winner_name, i.answer, i.current_text) for i in p.items],
            [(f"第 {n} 題", f"G{n + 4}", EMPTY, f"第 {n} 組", ANSWER.format(g=n, p=n), "（空白）") for n in range(1, 5)],
        )
        self.assertEqual(p.summary_text, "4 格將寫入空白格、0 格將覆蓋既有內容、0 格已是相同內容、0 格無法定位")
        self.assertEqual([(s.title, s.text) for s in p.skipped],
                         [("第 5 題", "無組別送出，不寫入"), ("第 6 題", "未開放，不寫入")])
        self.assertEqual(self.google.writes, [])
        self.assertNotIn("update_values", self.google.calls)

    def test_existing_and_same_content(self):
        """「作答格已有內容」「已是相同內容」。"""
        self.four_winners()
        self.sheet.set("G5", "老師筆記")
        self.sheet.set("G6", "  " + ANSWER.format(g=2, p=2) + " ")
        p = self.preview()
        first, second = p.items[0], p.items[1]
        self.assertEqual((first.status, first.status_text, first.current_text), (OVERWRITE, "已有內容，將覆蓋", "老師筆記"))
        self.assertEqual((second.status, second.status_text), (SAME, "已是相同內容，不需寫入"))
        self.assertEqual(p.summary_text, "2 格將寫入空白格、1 格將覆蓋既有內容、1 格已是相同內容、0 格無法定位")
        self.assertTrue(p.has_overwrite)

    def test_hidden_cell(self):
        """「作答格被隱藏」。"""
        self.four_winners()
        self.sheet.hidden_rows.add(8)
        p = self.preview()
        self.assertEqual([i.hidden for i in p.items], [False, False, False, True])
        self.assertEqual(p.items[3].status, EMPTY)

    def test_inserted_rows_move_the_target(self):
        """「插入列後寫入新位置」。"""
        self.four_winners()
        self.google.insert_rows(self.book.spreadsheet_id, 0, 5, 2)  # 在第 1 題上方插入 2 列
        self.sheet.set("G5", "插入的說明")  # 原位置現在是其他內容
        p = self.preview()
        self.assertEqual([i.cell for i in p.items], ["G7", "G8", "G9", "G10"])
        before = self.cells()
        self.confirm(p)
        self.assertEqual(self.changed(before), {"G7", "G8", "G9", "G10"})
        self.assertEqual(self.sheet.text("G5"), "插入的說明")
        self.assertEqual(self.sheet.text("G7"), ANSWER.format(g=1, p=1))

    def test_merged_answer_cell_writes_top_left(self):
        self.four_winners()
        self.sheet.merge("F5", "H5")
        p = self.preview()
        self.assertEqual(p.items[0].cell, "F5")
        self.confirm(p)
        self.assertEqual(self.sheet.text("F5"), ANSWER.format(g=1, p=1))
        self.assertEqual(self.sheet.text("G5"), "")

    def test_missing_annotation(self):
        """「找不到標註」：匯入時位置空白且沒有任何標註，可勾選。"""
        self.four_winners()
        self.drop_row_annotations(7)
        p = self.preview()
        item = self.item(p, "第 3 題")
        self.assertEqual((item.status, item.fallback_cell, item.current_text, item.tickable), (MISSING, "G7", "（空白）", True))
        self.assertIsNone(item.cell)
        self.assertEqual(p.summary_text, "3 格將寫入空白格、0 格將覆蓋既有內容、0 格已是相同內容、1 格無法定位")

    def test_fallback_is_now_another_questions_answer_cell(self):
        """「匯入時的位置已是其他題的格子」：刪除第 7 列後，第 4 題的作答格移到 G7。"""
        self.four_winners()
        self.google.delete_rows(self.book.spreadsheet_id, 0, 7, 1)
        p = self.preview()
        item = self.item(p, "第 3 題")
        self.assertEqual(item.status, MISSING)
        self.assertEqual(item.fallback_blocked, "匯入時位置 G7 目前是第 4 題的作答格，無法寫入")
        self.assertFalse(item.tickable)
        self.assertEqual(self.item(p, "第 4 題").cell, "G7")

    def test_fallback_is_now_a_question_cell(self):
        self.four_winners()
        doc = question_set_doc(self.question_set)
        doc["questions"] = [q for q in doc["questions"] if q["key"] != "q003"]
        doc["questions"][3]["parts"][0]["questionCell"] = "G7"  # 第 5 題的題目格放到第 3 題原本的作答格
        self.reannotate(doc)
        item = self.item(self.preview(), "第 3 題")
        self.assertEqual(item.fallback_blocked, "匯入時位置 G7 目前是第 5 題的題目格，無法寫入")

    def test_two_fallbacks_in_the_same_merged_cell(self):
        self.four_winners()
        self.drop_row_annotations(7)
        self.drop_row_annotations(8)
        self.sheet.merge("G7", "G8")
        p = self.preview()
        self.assertEqual(self.item(p, "第 3 題").fallback_blocked, "匯入時位置 G7 與第 4 題的匯入時位置相同，無法寫入")
        self.assertEqual(self.item(p, "第 4 題").fallback_blocked, "匯入時位置 G7 與第 3 題的匯入時位置相同，無法寫入")

    def test_duplicated_annotation(self):
        """「標註重複」：同一作答格的標註出現在兩列。"""
        self.four_winners()
        row6 = next(m for m in self.book.metadata if m.location_type == "ROW" and m.index == 5)
        from google_sheets.testing import FakeMetadata

        self.book.metadata.append(FakeMetadata(row6.project, row6.key, row6.value, "ROW", 0, 20))
        p = self.preview()
        item = self.item(p, "第 2 題")
        self.assertEqual((item.status, item.status_text, item.cell), (DUPLICATED, "作答格標註重複", None))

    def test_not_this_sheet(self):
        """「不是本場活動的學習單」。"""
        self.four_winners()
        self.book.metadata = []
        err = self.error(self.preview)
        self.assertEqual(err.code, "NOT_THIS_SHEET")
        self.assertEqual(err.error.message, "這份學習單上找不到本場活動的作答格標註")
        self.assertEqual(err.error.hint, "請確認是否為本場活動使用的學習單：期中複習／學習單")
        self.assertEqual(err.sheet_link, ("期中複習／學習單", self.question_set.source_url))

    def test_nothing_to_write_does_not_call_google(self):
        """「全部無人送出」。"""
        self.start()
        self.finish(1)
        self.finish(2)
        err = self.error(self.preview)
        self.assertEqual((err.code, err.error.message, err.error.hint),
                         ("NOTHING_TO_WRITE", "本場活動沒有搶答成功的答案可寫回", "可先匯出 CSV 保存結果"))
        self.assertEqual(self.google.calls, [])

    def test_no_activity(self):
        self.assertEqual(self.error(self.preview).code, "NO_ACTIVITY_RESULTS")

    def test_reimporting_another_sheet_keeps_the_target(self):
        """「活動開始後重新匯入另一份學習單」。"""
        from activities.tests.helpers import make_question_set

        self.four_winners()
        services.end_activity(self.teacher)
        make_question_set(self.teacher, spreadsheet_title="另一份學習單")
        p = self.preview()
        self.assertEqual(p.target_text, "期中複習／學習單")
        self.assertEqual(p.spreadsheet_id, self.book.spreadsheet_id)

    def test_renamed_sheet(self):
        """「分頁被改名」。"""
        self.four_winners()
        self.sheet.title = "第一週"
        p = self.preview()
        self.assertEqual(p.target_text, "期中複習／第一週")
        self.confirm(p)
        self.assertEqual(self.sheet.text("G5"), ANSWER.format(g=1, p=1))

    def test_answering_question_is_skipped(self):
        """「作答中也可以寫回」。"""
        self.start()
        self.finish(1, 1)
        self.finish(2, 2)
        self.open(3)
        self.submit(3, 3, "作答中")
        p = self.preview()
        self.assertEqual([i.title for i in p.items], ["第 1 題", "第 2 題"])
        self.assertIn(("第 3 題", "作答中，結束後才可寫回"), [(s.title, s.text) for s in p.skipped])

    def test_only_valid_round(self):
        """「只讀有效輪次」。"""
        self.start()
        self.finish(2, 1, answers={1: ["作廢的答案"]})
        self.simulate_reopen(2)
        self.submit(3, 2, "新一輪的答案")
        self.close(2)
        p = self.preview()
        self.assertEqual([(i.winner_name, i.answer) for i in p.items], [("第 3 組", "新一輪的答案")])
        self.confirm(p)
        self.assertEqual(self.sheet.text("G6"), "新一輪的答案")
        self.assertNotIn("作廢的答案", repr(self.cells()))


class GroupPreviewTests(Base):
    questions = [single("一"), group("題幹", "甲", "乙"), single("三")]

    def test_group_parts(self):
        """「題組的預覽項目」「題組各小題寫入各自的作答格」。"""
        self.start()
        self.finish(2, 1, answers={1: ["甲的答案", "乙的答案"]})
        p = self.preview()
        self.assertEqual([(i.title, i.cell, i.winner_name, i.answer) for i in p.items],
                         [("第 2 題（1）", "G6", "第 1 組", "甲的答案"), ("第 2 題（2）", "G7", "第 1 組", "乙的答案")])
        before = self.cells()
        outcome = self.confirm(p)
        self.assertEqual(self.changed(before), {"G6", "G7"})
        self.assertEqual((self.sheet.text("G6"), self.sheet.text("G7")), ("甲的答案", "乙的答案"))
        self.assertEqual(outcome.text, "已寫回 2 格（1 題）")

    def test_fallback_is_same_questions_other_part_question_cell(self):
        self.start()
        self.finish(2, 1)
        doc = question_set_doc(self.question_set)
        group_q = doc["questions"][1]
        group_q["parts"][0]["answerCell"] = None  # （1）的作答格標註不見了
        group_q["parts"][1]["questionCell"] = "G6"  # （2）的題目格現在在（1）原本的作答格
        self.reannotate(doc)
        item = self.item(self.preview(), "第 2 題（1）")
        self.assertEqual(item.fallback_blocked, "匯入時位置 G6 目前是第 2 題（2）的題目格，無法寫入")


# ====================================================================== 預覽暫存（5.3）


class StoreTests(Base):
    def test_new_preview_replaces_old(self):
        self.four_winners()
        first = self.preview()
        second = self.preview()
        self.assertEqual(self.error(self.confirm, first).code, "PREVIEW_EXPIRED")
        self.confirm(second)

    def test_expires_after_15_minutes(self):
        self.four_winners()
        p = self.preview()
        self.clock.advance(15 * 60 + 1)
        err = self.error(self.confirm, p)
        self.assertEqual((err.code, err.error.message, err.error.hint, err.retry_preview),
                         ("PREVIEW_EXPIRED", "預覽已失效", "請重新預覽", True))
        self.assertEqual(self.google.writes, [])

    def test_other_users_and_bad_ids(self):
        self.four_winners()
        p = self.preview()
        other = self.student(1)
        self.assertEqual(self.error(writeback.confirm, other, p.preview_id, "", []).code, "PREVIEW_EXPIRED")
        for bad in ("", "short", "x" * 12, None):
            self.assertEqual(self.error(writeback.confirm, self.teacher, bad, "", []).code, "PREVIEW_EXPIRED")

    def test_writing_preview_survives_a_new_preview(self):
        self.four_winners()
        p = self.preview()
        p.state = writeback.WRITING
        self.preview()
        self.assertIn(p.preview_id, writeback._store.previews)


# ====================================================================== 確認（5.4）


class ConfirmTests(Base):
    def test_success_writes_only_answer_cells(self):
        """「確認寫回成功」「只寫入成功組別」。"""
        self.start()
        self.finish(1, 2, 1, 3)
        for n in range(2, 5):
            self.finish(n, n)
        p = self.preview()
        before = self.cells()
        metadata_before = [(m.key, m.value, m.location_type, m.index) for m in self.book.metadata]
        outcome = self.confirm(p)
        self.assertEqual(outcome.text, "已寫回 4 格（4 題）")
        self.assertEqual(outcome.url, self.question_set.source_url)
        self.assertEqual(self.changed(before), {"G5", "G6", "G7", "G8"})
        self.assertEqual(self.sheet.text("G5"), ANSWER.format(g=2, p=1))
        self.assertNotIn(ANSWER.format(g=1, p=1), repr(self.cells()))  # 第 2 名的答案沒有寫入
        self.assertEqual(len(self.google.writes), 1)  # 單一批次
        # 「寫回不影響標註」：標註不變，重新匯入時帶回同樣的標註
        self.assertEqual([(m.key, m.value, m.location_type, m.index) for m in self.book.metadata], metadata_before)
        token = self.google._issue(False).access_token
        restored, warnings = codec.decode(self.google.search_metadata(token, self.book.spreadsheet_id, 0),
                                          self.google.get_grid(token, self.book.spreadsheet_id, "學習單", 20, 10))
        self.assertEqual(warnings, [])
        self.assertEqual([q["parts"][0]["answerCell"] for q in restored["questions"]][:4], ["G5", "G6", "G7", "G8"])

    def test_formula_like_answers_are_plain_text(self):
        """「公式與數字開頭的答案」。"""
        self.start()
        answers = {1: ["=1+1"], 2: ["-5"], 3: ["@SUM(A1)"], 4: ["第一行\n第二行"]}
        for n in range(1, 5):
            self.finish(n, n, answers=answers)
        self.confirm(self.preview())
        self.assertEqual([self.sheet.text(f"G{r}") for r in range(5, 9)], ["=1+1", "-5", "@SUM(A1)", "第一行\n第二行"])

    def test_overwrite_all(self):
        """「全部覆蓋」。"""
        self.four_winners()
        self.sheet.set("G5", "老師筆記")
        outcome = self.confirm(self.preview(), mode=writeback.OVERWRITE_ALL)
        self.assertEqual(outcome.text, "已寫回 4 格（4 題），其中 1 格覆蓋既有內容")
        self.assertEqual(self.sheet.text("G5"), ANSWER.format(g=1, p=1))

    def test_skip_non_empty(self):
        """「略過已有內容的格子」。"""
        self.four_winners()
        self.sheet.set("G5", "老師筆記")
        outcome = self.confirm(self.preview(), mode=writeback.SKIP_NON_EMPTY)
        self.assertEqual(outcome.text, "已寫回 3 格（3 題）；略過 1 格（已有內容 1）")
        self.assertEqual(self.sheet.text("G5"), "老師筆記")

    def test_mode_required_and_validated(self):
        """「未選擇覆蓋方式就送出」與不合法的覆蓋選項。"""
        self.four_winners()
        self.sheet.set("G5", "老師筆記")
        p = self.preview()
        err = self.error(self.confirm, p)
        self.assertEqual((err.code, err.status, err.keep_preview), ("OVERWRITE_REQUIRED", 400, True))
        self.assertEqual(self.error(self.confirm, p, mode="ALL").code, "INVALID_MODE")
        self.assertEqual(self.google.writes, [])
        self.confirm(p, mode=writeback.SKIP_NON_EMPTY)  # 預覽仍可使用

    def test_same_content_everywhere_does_not_call_google_write(self):
        self.start()
        self.finish(1, 1)
        self.sheet.set("G5", ANSWER.format(g=1, p=1))
        outcome = self.confirm(self.preview())
        self.assertEqual(outcome.text, "已寫回 0 格（0 題）")
        self.assertNotIn("update_values", self.google.calls)

    def test_tick_fallback(self):
        """「勾選寫入匯入時的位置」：勾選寫入、未勾選略過。"""
        self.four_winners()
        self.drop_row_annotations(7)
        p = self.preview()
        outcome = self.confirm(p)
        self.assertEqual(outcome.text, "已寫回 3 格（3 題）；略過 1 格（找不到標註 1）")
        self.assertEqual(self.sheet.text("G7"), "")
        p = self.preview()
        outcome = self.confirm(p, fallback=[self.item(p, "第 3 題").key])
        self.assertEqual(self.sheet.text("G7"), ANSWER.format(g=3, p=3))
        self.assertEqual(outcome.text, "已寫回 1 格（1 題）")

    def test_ticked_fallback_with_content_needs_mode(self):
        self.four_winners()
        self.drop_row_annotations(7)
        self.sheet.set("G7", "原有內容")
        p = self.preview()
        item = self.item(p, "第 3 題")
        self.assertTrue(item.fallback_overwrites)
        self.assertFalse(p.has_overwrite)
        self.assertTrue(p.may_need_mode)
        self.confirm(p)  # 未勾選時不需要選擇覆蓋方式
        p = self.preview()
        self.assertEqual(self.error(self.confirm, p, fallback=[item.key]).code, "OVERWRITE_REQUIRED")
        outcome = self.confirm(p, mode=writeback.SKIP_NON_EMPTY, fallback=[item.key])
        self.assertEqual(outcome.text, "已寫回 0 格（0 題）；略過 1 格（已有內容 1）")
        p = self.preview()
        outcome = self.confirm(p, mode=writeback.OVERWRITE_ALL, fallback=[item.key])
        self.assertEqual(outcome.text, "已寫回 1 格（1 題），其中 1 格覆蓋既有內容")
        self.assertEqual(self.sheet.text("G7"), ANSWER.format(g=3, p=3))

    def test_blocked_or_unknown_fallback_is_rejected(self):
        """「直接送出不可勾選的項目」，以及不屬於本預覽、重複的 key。"""
        self.four_winners()
        self.google.delete_rows(self.book.spreadsheet_id, 0, 7, 1)
        p = self.preview()
        blocked = self.item(p, "第 3 題").key
        for keys in ([blocked], ["zzzz:0"], [self.item(p, "第 1 題").key]):
            err = self.error(self.confirm, p, fallback=keys)
            self.assertEqual((err.code, err.error.message, err.error.hint),
                             ("INVALID_FALLBACK", "勾選的「寫入匯入時的位置」不正確", "請重新預覽後再勾選"))
        self.assertEqual(self.google.writes, [])
        outcome = self.confirm(p)  # 「匯入時的位置已是其他題的格子」：G7 只寫入第 4 題的答案
        self.assertEqual(self.sheet.text("G7"), ANSWER.format(g=4, p=4))
        self.assertEqual(outcome.text, "已寫回 3 格（3 題）；略過 1 格（找不到標註 1）")

    def test_duplicated_and_mixed_outcome(self):
        """「標註重複」「覆蓋與略過並存」。"""
        self.start()
        for n in range(1, 5):
            self.finish(n, n)
        row6 = next(m for m in self.book.metadata if m.location_type == "ROW" and m.index == 5)
        from google_sheets.testing import FakeMetadata

        self.book.metadata.append(FakeMetadata(row6.project, row6.key, row6.value, "ROW", 0, 20))  # 第 2 題重複
        self.drop_row_annotations(7)  # 第 3 題找不到
        self.sheet.set("G8", "老師筆記")  # 第 4 題將覆蓋
        before = self.cells()
        outcome = self.confirm(self.preview(), mode=writeback.OVERWRITE_ALL)
        self.assertEqual(outcome.text, "已寫回 2 格（2 題），其中 1 格覆蓋既有內容；略過 2 格（找不到標註 1、標註重複 1）")
        self.assertEqual(self.changed(before), {"G5", "G8"})

    def test_stale_sheet(self):
        """「預覽後有人修改作答格」。"""
        self.four_winners()
        p = self.preview()
        self.sheet.set("G7", "別人剛輸入的")
        err = self.error(self.confirm, p)
        self.assertEqual((err.code, err.error.message, err.retry_preview),
                         ("STALE", "學習單在預覽後有變動（第 3 題作答格），請重新預覽", True))
        self.assertEqual(self.google.writes, [])
        self.assertEqual(self.error(self.confirm, p).code, "PREVIEW_EXPIRED")  # 只能重新預覽

    def test_stale_results(self):
        """「預覽後搶答結果改變」。"""
        self.start()
        self.finish(1, 1)
        self.open(3)
        p = self.preview()
        self.submit(2, 3, "後來的答案")
        self.close(3)
        err = self.error(self.confirm, p)
        self.assertEqual(err.error.message, "搶答結果在預覽後有變動（第 3 題），請重新預覽")
        self.assertEqual(self.google.writes, [])

    def test_events(self):
        """「寫回留下紀錄」「寫回失敗也留下紀錄」。"""
        self.four_winners()
        self.sheet.set("G5", "老師筆記")
        self.confirm(self.preview(), mode=writeback.OVERWRITE_ALL)
        event = ExportEvent.objects.get()
        self.assertEqual(
            (event.type, event.actor, event.spreadsheet_id, event.written, event.overwritten, event.skipped,
             event.failure_code),
            (ExportEvent.Type.WRITEBACK_SUCCEEDED, self.teacher, self.book.spreadsheet_id, 4, 1, 0, None),
        )
        self.book.permission = "view"
        p = self.preview()
        self.sheet.set("G5", "老師筆記")
        p = self.preview()
        self.error(self.confirm, p, mode=writeback.OVERWRITE_ALL)
        failed = ExportEvent.objects.filter(type=ExportEvent.Type.WRITEBACK_FAILED).get()
        self.assertEqual(failed.failure_code, "SHEET_NO_EDIT_PERMISSION")
        text = repr(list(ExportEvent.objects.values()))
        self.assertNotIn("答案", text)
        self.assertNotIn("老師筆記", text)


# ====================================================================== 冪等與並行（5.5）


class IdempotencyTests(Base):
    def test_done_returns_the_same_outcome(self):
        self.four_winners()
        p = self.preview()
        first = self.confirm(p)
        second = self.confirm(p)
        self.assertIs(first, second)
        self.assertEqual(len(self.google.writes), 1)
        self.assertEqual(ExportEvent.objects.count(), 1)

    def test_writing_is_in_progress(self):
        self.four_winners()
        p = self.preview()
        p.state = writeback.WRITING
        err = self.error(self.confirm, p)
        self.assertEqual((err.code, err.error.message), ("IN_PROGRESS", "寫回進行中，請稍候"))
        p.state = writeback.READY
        writeback._store.writing = True  # 另一份預覽正在寫入
        self.assertEqual(self.error(self.confirm, p).code, "IN_PROGRESS")


# ====================================================================== Google 錯誤（5.6）


class GoogleErrorTests(Base):
    def setUp(self):
        super().setUp()
        self.four_winners()

    def assert_untouched(self, before):
        self.assertEqual(self.changed(before), set())
        self.assertEqual(self.google.writes, [])

    def test_not_configured(self):
        with override_settings(GOOGLE_CONFIGURED=False):
            err = self.error(self.preview)
        self.assertEqual((err.error.message, err.error.hint), ("系統尚未設定 Google 試算表串接", "請聯絡系統管理者"))

    def test_not_connected_and_expired(self):
        """「尚未連結或授權已失效」。"""
        p = self.preview()
        self.google.revoke_everything()
        GoogleConnection.objects.filter(user=self.teacher).update(access_token_expires_at=None)
        err = self.error(self.confirm, p)
        self.assertEqual((err.code, err.error.message, err.google_link),
                         ("GOOGLE_AUTH_EXPIRED", "Google 帳號授權已失效，請重新連結 Google 帳號", True))
        err = self.error(self.preview)
        self.assertEqual((err.code, err.error.message, err.error.hint, err.google_link),
                         ("GOOGLE_NOT_CONNECTED", "請先連結 Google 帳號", "請到「題目管理」按「連結 Google 帳號」", True))

    def test_spreadsheet_or_tab_deleted(self):
        """「試算表或分頁被刪除」。"""
        self.book.sheets = [FakeSheet(5, "備用")]
        err = self.error(self.preview)
        self.assertEqual(err.error.message, "找不到學習單分頁「學習單」，請確認分頁是否被刪除")
        del self.google.spreadsheets[self.book.spreadsheet_id]
        err = self.error(self.preview)
        self.assertEqual((err.error.message, err.error.hint),
                         ("找不到這份試算表，可能已被刪除或移除共用", "請確認「期中複習」仍存在並分享給你連結的 Google 帳號"))

    def test_no_view_permission(self):
        self.book.permission = "none"
        self.assertEqual(self.error(self.preview).error.message, "你連結的 Google 帳號沒有這份試算表的檢視權限")

    def test_no_edit_permission_then_retry(self):
        """「沒有編輯權限」：失敗後在同一份預覽上重試。"""
        p = self.preview()
        before = self.cells()
        self.book.permission = "view"
        err = self.error(self.confirm, p)
        self.assertEqual((err.error.message, err.error.hint, err.keep_preview),
                         ("你連結的 Google 帳號沒有這份試算表的編輯權限", "請試算表擁有者將你設為編輯者；試算表未被修改", True))
        self.assert_untouched(before)
        self.book.permission = "edit"
        self.assertEqual(self.confirm(p).written_cells, 4)

    def test_protected_answer_cells(self):
        """「作答格位於受保護範圍」：先檢查，不呼叫寫入；例外範圍與只顯示警告不算。"""
        self.google.protect(self.book.spreadsheet_id, 0, area_of("G:G"), exceptions=(area_of("G5:G6"),))
        self.google.protect(self.book.spreadsheet_id, 0, area_of("5:5"), warning_only=True)
        p = self.preview()
        before = self.cells()
        err = self.error(self.confirm, p)
        self.assertEqual((err.code, err.error.message, err.error.hint),
                         ("SHEET_PROTECTED_RANGE", "第 3、4 題作答格位於受保護範圍，無法寫入",
                          "請擁有者解除保護或將你加入可編輯名單；試算表未被修改"))
        self.assert_untouched(before)
        self.assertNotIn("update_values", self.google.calls)
        self.assertEqual(ExportEvent.objects.get().failure_code, "SHEET_PROTECTED_RANGE")

    def test_protection_added_after_recheck_is_rejected_by_google(self):
        p = self.preview()
        before = self.cells()
        self.google.fail("update_values", 403, "PERMISSION_DENIED")
        err = self.error(self.confirm, p)
        self.assertEqual(err.code, "SHEET_NO_EDIT_PERMISSION")
        self.assert_untouched(before)

    def test_timeout_then_retry(self):
        """「Google 逾時」：沒有只寫入部分格子，可在同一份預覽上再確認。"""
        p = self.preview()
        before = self.cells()
        self.google.fail("update_values", 0, "TIMEOUT")
        err = self.error(self.confirm, p)
        self.assertEqual((err.error.message, err.error.hint),
                         ("暫時無法連線到 Google 試算表，請稍後再試", "可稍後再按「確認寫回」重試"))
        self.assert_untouched(before)
        self.assertEqual(self.confirm(p).written_cells, 4)

    def test_rate_limited(self):
        self.google.fail("get_spreadsheet", 429, "RESOURCE_EXHAUSTED")
        err = self.error(self.preview)
        self.assertEqual((err.error.message, err.error.hint),
                         ("暫時無法連線到 Google 試算表，請稍後再試", "Google 使用量暫時超過上限，請稍後重試"))


class TimeHelpersTests(Base):
    def test_ttl_constant(self):
        self.assertEqual(writeback.PREVIEW_TTL, timedelta(minutes=15))
