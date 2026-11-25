"""teacher-navigation spec「題目管理畫面」（task 6.1）與頁面內嵌資料（task 6.2）。"""

import json
import re

from django.urls import reverse

from .helpers import QuestionTestCase, single_sample_doc


class ManagePageTests(QuestionTestCase):
    def main(self, response):
        html = response.content.decode()
        return html[html.index("<main"): html.index("</main>")]

    def test_blocks_in_order_and_menu_current(self):
        self.connect_google()
        book = self.add_single()
        self.import_doc(book, single_sample_doc())
        page = self.page()
        main = self.main(page)
        order = [main.index(t) for t in ("<h2 class=\"page-title\">題目管理</h2>", "Google 帳號", "匯入學習單", "目前題目集")]
        self.assertEqual(order, sorted(order))
        self.assertIn("site-main--wide", main)
        self.assertRegex(page.content.decode(), r'href="/teacher/questions/" aria-current="page">題目管理<')
        # 題目管理畫面不放前往搶答活動或學生管理的按鈕（由選單提供）
        self.assertNotIn('href="/teacher/"', main)
        self.assertNotIn('href="/teacher/students/"', main)

    def test_draft_order_and_embedded_payload(self):
        self.connect_google()
        book = self.add_single()
        self.read(book)
        page = self.page()
        main = self.main(page)
        self.assertLess(main.index("匯入學習單"), main.index("data-draft"))
        self.assertLess(main.index("data-draft"), main.index("目前題目集"))
        html = page.content.decode()
        raw = re.search(r'<script id="annotation-draft" type="application/json">(.*?)</script>', html, re.S).group(1)
        data = json.loads(raw)
        self.assertEqual(
            set(data),
            {"id", "revision", "sheetTitle", "grid", "annotations", "validation", "saveUrl", "previewUrl", "maxQuestions", "maxParts"},
        )
        self.assertEqual(data["saveUrl"], reverse("question_draft_annotations", args=[self.draft().id]))
        for secret in self.google.issued_secrets:
            self.assertNotIn(secret, html)
        self.assertIn("/static/js/annotation.js", html)

    def test_preview_page_has_no_editor_script(self):
        self.connect_google()
        book = self.add_single()
        self.read(book)
        self.save(single_sample_doc())
        html = self.preview().content.decode()
        self.assertNotIn("annotation.js", html)
        self.assertIn("data-submit-once", html)
