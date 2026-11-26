"""寫回與匯出的端點、入口與畫面片段（tasks 6.1、6.2）。"""

import re

from django.test import Client
from django.urls import reverse

from activities import services
from results import writeback

from .helpers import WritebackTestCase


def compact(html: str) -> str:
    return re.sub(r"\s+", " ", html)


class EndpointTests(WritebackTestCase):
    def setUp(self):
        super().setUp()
        self.start()
        self.finish(1, 1, answers={1: ["不能給學生看的答案"]})
        self.teacher_c = self.teacher_client()

    def post_preview(self, client=None):
        return (client or self.teacher_c).post(reverse("writeback_preview"))

    def post_confirm(self, data, client=None):
        return (client or self.teacher_c).post(reverse("writeback_confirm"), data)

    def test_preview_and_confirm_return_fragments(self):
        response = self.post_preview()
        self.assertEqual(response.status_code, 200)
        html = self.json(response)["html"]
        preview_id = re.search(r'data-preview="([^"]+)"', html).group(1)
        response = self.post_confirm({"preview": preview_id})
        self.assertEqual(response.status_code, 200)
        result = compact(self.json(response)["html"])
        self.assertIn("已寫回 1 格（1 題）", result)
        self.assertIn(f'href="{self.question_set.source_url}" target="_blank" rel="noopener noreferrer">開啟試算表</a>', result)
        self.assertIn("關閉", result)
        self.assertEqual(self.sheet.text("G5"), "不能給學生看的答案")

    def test_confirm_sends_mode_and_fallback(self):
        self.finish(2, 2)
        self.drop_row_annotations(5)
        self.sheet.set("G5", "原有內容")
        html = self.json(self.post_preview())["html"]
        preview_id = re.search(r'data-preview="([^"]+)"', html).group(1)
        self.assertIn('name="fallback" value="q001:0" data-overwrite', html)
        response = self.post_confirm({"preview": preview_id, "fallback": "q001:0"})
        self.assertEqual(response.status_code, 400)
        data = self.json(response)
        self.assertTrue(data["keep_preview"])
        self.assertEqual(data["error"]["message"], "有作答格已有內容，請選擇「全部覆蓋」或「略過已有內容的格子」")
        response = self.post_confirm({"preview": preview_id, "fallback": "q001:0", "mode": "OVERWRITE_ALL"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.sheet.text("G5"), "不能給學生看的答案")

    def test_error_fragments(self):
        response = self.post_confirm({"preview": "x" * 12})
        self.assertEqual(response.status_code, 410)
        data = self.json(response)
        self.assertFalse(data["keep_preview"])
        html = compact(data["html"])
        self.assertIn("預覽已失效", html)
        self.assertIn("data-writeback-retry", html)
        self.assertIn('role="alert"', html)

        self.google.revoke_everything()
        from google_sheets.models import GoogleConnection

        GoogleConnection.objects.all().delete()
        data = self.json(self.post_preview())
        html = compact(data["html"])
        self.assertIn("請先連結 Google 帳號", html)
        self.assertIn(f'href="{reverse("teacher_questions")}">前往連結 Google 帳號</a>', html)

        connect_again = __import__("results.tests.helpers", fromlist=["connect_google"]).connect_google
        connect_again(self.google, self.teacher)
        self.book.metadata = []
        html = compact(self.json(self.post_preview())["html"])
        self.assertIn("這份學習單上找不到本場活動的作答格標註", html)
        self.assertIn(f'本場活動的學習單：<a class="link" href="{self.question_set.source_url}"', html)

    def test_student_is_rejected(self):
        """「學生直接呼叫寫回」。"""
        student = self.student_client(1)
        p = writeback.preview(self.teacher)
        for response in (self.post_preview(student), self.post_confirm({"preview": p.preview_id}, student)):
            self.assertEqual(response.status_code, 403)
            body = response.content.decode()
            self.assertEqual(self.json(response)["error"]["message"], "此功能僅限老師使用")
            for secret in ("不能給學生看的答案", "第 1 組", "期中複習"):
                self.assertNotIn(secret, body)
        self.assertEqual(self.sheet.text("G5"), "")

    def test_not_logged_in_wrong_method_and_csrf(self):
        anonymous = Client()
        response = anonymous.post(reverse("writeback_preview"))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.json(response)["login_url"], reverse("login"))
        self.assertEqual(self.teacher_c.get(reverse("writeback_preview")).status_code, 405)
        self.assertEqual(self.teacher_c.get(reverse("writeback_confirm")).status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.teacher)
        self.assertEqual(strict.post(reverse("writeback_preview")).status_code, 403)


class PreviewFragmentTests(WritebackTestCase):
    def preview_html(self):
        return compact(self.json(self.teacher_client().post(reverse("writeback_preview")))["html"])

    def test_texts_and_escaping(self):
        """「答案含 HTML」與預覽片段的文字。"""
        self.start()
        self.finish(1, 1, answers={1: ["<b>粗體</b>\n第二行"]})
        self.finish(2, 2)
        self.finish(3)
        self.sheet.set("G6", "老師筆記")
        self.sheet.hidden_rows.add(5)
        self.drop_row_annotations(9)  # 第 5 題（未開放）不受影響
        html = self.preview_html()
        self.assertIn("&lt;b&gt;粗體&lt;/b&gt;\n第二行".replace("\n", " "), html)
        self.assertNotIn("<b>粗體</b>", html)
        self.assertIn("目標：", html)
        self.assertIn("期中複習／學習單", html)
        self.assertIn("1 格將寫入空白格、1 格將覆蓋既有內容、0 格已是相同內容、0 格無法定位", html)
        self.assertIn("作答格 G5（此格目前被隱藏）", html)
        self.assertIn("搶答成功：第 1 組", html)
        self.assertIn("將寫入：", html)
        self.assertIn("目前內容：</span><span class=\"writeback-text\">（空白）", html)
        self.assertIn("已有內容，將覆蓋", html)
        self.assertIn("writeback-item--overwrite", html)
        self.assertIn("第 3 題：無組別送出，不寫入", html)
        self.assertIn("第 4 題：未開放，不寫入", html)
        self.assertIn("有作答格已有內容，請選擇：", html)
        self.assertIn('value="OVERWRITE_ALL"> 全部覆蓋', html)
        self.assertIn('value="SKIP_NON_EMPTY"> 略過已有內容的格子，只寫入空白格', html)
        self.assertIn('class="btn btn--secondary" data-writeback-confirm>確認寫回', html)
        self.assertIn(">取消</button>", html)

    def test_mode_box_only_when_needed(self):
        self.start()
        self.finish(1, 1)
        html = self.preview_html()
        self.assertNotIn("data-writeback-mode", html)
        self.assertNotIn("data-needs-mode", html)

    def test_missing_blocked_and_duplicated_items(self):
        self.start()
        for n in (1, 2, 3, 4):
            self.finish(n, n)
        self.google.delete_rows(self.book.spreadsheet_id, 0, 6, 1)  # 第 2 題找不到，G6 現在是第 3 題的作答格
        self.drop_row_annotations(7)  # 第 4 題（現在在第 7 列）找不到，G8 現在是第 5 題的作答格
        row5 = next(m for m in self.book.metadata if m.location_type == "ROW" and m.index == 4)
        from google_sheets.testing import FakeMetadata

        self.book.metadata.append(FakeMetadata(row5.project, row5.key, row5.value, "ROW", 0, 30))  # 第 1 題重複
        html = self.preview_html()
        self.assertIn("作答格標註重複，無法判斷位置，將略過；請重新匯入學習單修正標註", html)
        self.assertIn("找不到作答格標註（匯入時位置：G6，目前內容：", html)
        self.assertIn("匯入時位置 G6 目前是第 3 題的作答格，無法寫入", html)
        self.assertIn("匯入時位置 G8 目前是第 5 題的作答格，無法寫入", html)
        self.assertNotIn('name="fallback"', html)
        self.assertIn("1 格將寫入空白格、0 格將覆蓋既有內容、0 格已是相同內容、3 格無法定位", html)
        self.assertNotIn("{#", html)


class EntryTests(WritebackTestCase):
    def page(self):
        return compact(self.teacher_client().get(reverse("teacher_activity")).content.decode())

    def test_disabled_without_any_activity(self):
        """「從未有任何活動」。"""
        html = self.page()
        self.assertIn('aria-label="寫回與匯出"', html)
        self.assertIn("data-writeback-open disabled>寫回 Google 試算表", html)
        self.assertIn('disabled>匯出結果 CSV', html)
        self.assertIn("尚無搶答活動結果可寫回或匯出", html)
        self.assertNotIn("保存本場結果", html)
        self.assertIn("data-writeback-dialog", html)
        self.assertIn("js/result-export.js", html)

    def test_enabled_in_every_phase(self):
        self.start()  # 等待開放
        phases = [self.page()]
        self.open(1)  # 作答中
        phases.append(self.page())
        self.close(1)  # 已結束
        phases.append(self.page())
        for html in phases:
            self.assertIn("data-writeback-open>寫回 Google 試算表", html)
            self.assertNotIn("尚無搶答活動結果可寫回或匯出", html)

    def test_save_panel_after_activity_ended(self):
        """「活動結束摘要中的入口」。"""
        self.start()
        self.finish(1, 1)
        services.end_activity(self.teacher)
        html = self.page()
        self.assertIn("保存本場結果", html)
        self.assertEqual(html.count("data-writeback-open>寫回 Google 試算表"), 2)
        self.assertEqual(html.count(">匯出結果 CSV</button>"), 2)

    def test_poll_region_includes_toolbar(self):
        self.start()
        state = self.teacher_state(self.teacher_client())
        self.assertIn("data-writeback-open>寫回 Google 試算表", compact(state["html"]))
