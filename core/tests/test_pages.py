"""app-foundation 的錯誤格式、UI 風格與 teacher-navigation 的頁面與選單（tasks 3.x、5.5、5.6）。"""

import re
from pathlib import Path

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.testing import create_student, create_teacher

TEACHER_PAGES = [
    ("teacher_activity", "搶答活動", "activity"),
    ("teacher_questions", "題目管理", "questions"),
    ("student_manage", "學生管理", "students"),
]


def menu_links(html: str) -> list[tuple[str, str, bool]]:
    """回傳選單中的 (網址, 文字, 是否為目前項目)。"""
    menu = html.split('id="teacher-side-menu"', 1)[1]
    return [
        (href, label, bool(current))
        for href, current, label in re.findall(
            r'<a class="side-menu__link" href="([^"]+)"( aria-current="page")?>([^<]+)</a>', menu
        )
    ]


class StyleTests(TestCase):
    css_dir = Path(settings.BASE_DIR) / "static" / "css"

    def test_tokens_use_speckit_palette(self):
        tokens = (self.css_dir / "tokens.css").read_text(encoding="utf-8")
        for name, value in [
            ("--color-bg", "#faf7f0"),
            ("--color-surface", "#f5f0e6"),
            ("--color-primary", "#1f3a93"),
            ("--color-accent", "#ff6b4a"),
            ("--color-danger", "#b42318"),
            ("--color-text", "#2b2a27"),
            ("--touch-min", "44px"),
            ("--connection-banner-h", "2.5rem"),
            ("--answering-head-h", "5rem"),
        ]:
            self.assertIn(f"{name}: {value};", tokens)

    def test_clickable_elements_are_at_least_44px(self):
        css = (self.css_dir / "app.css").read_text(encoding="utf-8")
        for selector in [".btn", ".link", ".icon-btn", ".side-menu__link", ".input,\n.select"]:
            block = css.split(selector + " {", 1)[1].split("}", 1)[0]
            self.assertIn("min-height: var(--touch-min);", block, selector)

    def test_no_horizontal_scroll_rule(self):
        css = (self.css_dir / "app.css").read_text(encoding="utf-8")
        self.assertIn("overflow-x: clip;", css)
        self.assertNotIn("overflow-x: hidden", css)


class HeaderTests(TestCase):
    def test_header_for_logged_in_user(self):
        student = create_student()
        self.client.force_login(student)
        html = self.client.get(reverse("student_home")).content.decode()
        self.assertIn("課程搶答系統", html)
        self.assertIn("王小明（B1103）", html)
        self.assertIn("修改密碼", html)
        self.assertIn("登出", html)

    def test_login_page_has_no_user_menu(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertIn("課程搶答系統", html)
        self.assertNotIn("登出", html)
        self.assertNotIn("修改密碼", html)


class ErrorPageTests(TestCase):
    def test_unknown_url_shows_not_found(self):
        teacher = create_teacher()
        self.client.force_login(teacher)
        response = self.client.get("/dev")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "找不到這個頁面", status_code=404)
        response = self.client.get("/dev/")
        self.assertContains(response, "找不到這個頁面", status_code=404)

    @override_settings(ROOT_URLCONF="core.tests.urls_error")
    def test_server_error_hides_internal_details(self):
        client = Client(raise_request_exception=False)
        with self.assertLogs("django.request", level="ERROR"):
            response = client.get("/boom/")
        self.assertEqual(response.status_code, 500)
        html = response.content.decode()
        self.assertIn("系統發生非預期的錯誤", html)
        for leak in ("Traceback", "internal detail", "RuntimeError", ".py", "SELECT"):
            self.assertNotIn(leak, html)

    def test_expired_form_shows_friendly_message(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse("login"), {"account": "x", "password": "y"})
        self.assertEqual(response.status_code, 403)
        self.assertIn("這個頁面已過期", response.content.decode())

    def test_form_error_names_reason_and_fix_and_keeps_input(self):
        self.client.force_login(create_teacher())
        response = self.client.post(
            reverse("student_create"), {"student_id": "B11 03", "name": "王小明"}
        )
        self.assertEqual(response.status_code, 400)
        html = response.content.decode()
        self.assertIn("學號格式不正確", html)
        self.assertIn("學號須為 4–20 個英文字母或數字，不可含空白或符號", html)
        self.assertIn('value="王小明"', html)
        self.assertIn('aria-invalid="true"', html)


class TeacherPagesTests(TestCase):
    def setUp(self):
        self.teacher = create_teacher()
        self.client.force_login(self.teacher)

    def test_each_teacher_page_has_title_and_no_cache(self):
        for url_name, title, _ in TEACHER_PAGES:
            response = self.client.get(reverse(url_name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, f'<h2 class="page-title">{title}</h2>', html=True)
            self.assertIn("no-store", response["Cache-Control"])

    def test_menu_button_and_three_items_in_order(self):
        expected = [(reverse(n), t) for n, t, _ in TEACHER_PAGES]
        for url_name, title, _ in TEACHER_PAGES:
            html = self.client.get(reverse(url_name)).content.decode()
            self.assertIn('aria-label="開啟選單"', html)
            self.assertIn('aria-expanded="false"', html)
            self.assertIn('aria-controls="teacher-side-menu"', html)
            self.assertIn('role="dialog" aria-modal="true" aria-label="老師功能選單"', html)
            self.assertIn('aria-label="關閉選單"', html)
            links = menu_links(html)
            self.assertEqual([(href, label) for href, label, _ in links], expected)
            current = [label for _, label, is_current in links if is_current]
            self.assertEqual(current, [title])
            # 選單不含開發工具、修改密碼或登出
            menu = html.split('id="teacher-side-menu"', 1)[1]
            for text in ("開發工具", "修改密碼", "登出"):
                self.assertNotIn(text, menu)

    def test_menu_button_is_before_site_title(self):
        html = self.client.get(reverse("teacher_activity")).content.decode()
        self.assertLess(html.index("data-side-menu-toggle"), html.index("課程搶答系統</a>"))

    def test_student_manage_page_has_no_shortcuts_to_other_pages(self):
        html = self.client.get(reverse("student_manage")).content.decode()
        page_without_menu = html.split('<div class="side-menu"', 1)[0]
        self.assertNotIn(reverse("teacher_questions"), page_without_menu)
        self.assertNotIn(f'href="{reverse("teacher_activity")}"', page_without_menu)
        self.assertLess(html.index("學生帳號"), html.index("組別管理"))

    def test_password_page_has_no_menu_even_for_teacher(self):
        html = self.client.get(reverse("password_change")).content.decode()
        self.assertNotIn("data-side-menu", html)
        self.assertNotIn("開啟選單", html)


class StudentPagesHaveNoMenuTests(TestCase):
    def test_student_pages_have_no_menu(self):
        self.client.force_login(create_student())
        for url_name in ("student_home", "password_change"):
            html = self.client.get(reverse(url_name)).content.decode()
            self.assertNotIn("data-side-menu", html)
            self.assertNotIn("開啟選單", html)
            self.assertNotIn("老師功能選單", html)
