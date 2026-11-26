"""作答倒數規則（tasks 9.3；answer-countdown spec；SpecKit 007 contracts/ui-countdown.md）。"""

from datetime import timedelta

from django.test import SimpleTestCase
from django.urls import reverse

from activities.countdown import (
    EXPIRED,
    NORMAL,
    STUDENT_EXPIRED_TEXT,
    TEACHER_EXPIRED_TEXT,
    URGENT,
    URGENT_SEC,
    countdown_state,
    format_mmss,
    phase_for,
    remaining_seconds,
)

from .helpers import T0, ActivityTestCase


class CountdownRuleTests(SimpleTestCase):
    def test_speckit_table(self):
        """ui-countdown.md 的表格：剩餘毫秒 → 顯示文字與顏色狀態。"""
        rows = [
            (11000, "00:11", NORMAL),
            (10400, "00:11", NORMAL),
            (10000, "00:10", URGENT),
            (1, "00:01", URGENT),
            (0, STUDENT_EXPIRED_TEXT, EXPIRED),
        ]
        for remaining_ms, text, phase in rows:
            with self.subTest(remaining_ms=remaining_ms):
                state = countdown_state(T0 + timedelta(milliseconds=remaining_ms), T0, STUDENT_EXPIRED_TEXT)
                self.assertEqual((state["text"], state["phase"]), (text, phase))

    def test_threshold_and_format(self):
        self.assertEqual(URGENT_SEC, 10)
        self.assertEqual(remaining_seconds(10400), 11)
        self.assertEqual(phase_for(-5), EXPIRED)
        self.assertEqual(format_mmss(85), "01:25")
        self.assertEqual(format_mmss(600), "10:00")
        self.assertEqual(format_mmss(45), "00:45")

    def test_more_than_a_minute(self):
        """「超過一分鐘」：90 秒、已過 5 秒 → 01:25。"""
        state = countdown_state(T0 + timedelta(seconds=90), T0 + timedelta(seconds=5), STUDENT_EXPIRED_TEXT)
        self.assertEqual((state["text"], state["phase"]), ("01:25", NORMAL))

    def test_js_uses_same_rule(self):
        """live-sync.js 與 Python 使用同一組門檻與計算方式（兩端一起調整）。"""
        from pathlib import Path

        from django.conf import settings

        js = (Path(settings.BASE_DIR) / "static" / "js" / "live-sync.js").read_text(encoding="utf-8")
        self.assertIn("var URGENT_SEC = 10;", js)
        self.assertIn("Math.ceil(remainingMs / 1000)", js)
        self.assertIn("var TICK_MS = 250;", js)
        self.assertIn("var POLL_MS = 500;", js)

    def test_css_uses_only_primary_and_accent(self):
        from pathlib import Path

        from django.conf import settings

        css = (Path(settings.BASE_DIR) / "static" / "css" / "app.css").read_text(encoding="utf-8")
        value = css.split(".countdown__value {", 1)[1].split("}", 1)[0]
        self.assertIn("color: var(--color-primary);", value)
        urgent = css.split('.countdown[data-phase="urgent"] .countdown__value {', 1)[1].split("}", 1)[0]
        self.assertIn("color: var(--color-accent);", urgent)
        head = css.split(".answering-head {", 1)[1].split("}", 1)[0]
        self.assertIn("position: sticky;", head)
        self.assertIn("top: var(--answering-sticky-top, 0);", head)
        self.assertIn("scroll-margin-top", css.split(".answer-field textarea {", 1)[1].split("}", 1)[0])


class CountdownInitialRenderTests(ActivityTestCase):
    """首次產生頁面時就是正確的倒數文字與顏色（「中途重新整理」「剩 3 秒時重新整理」「設定 5 秒」）。"""

    def setUp(self):
        super().setUp()
        self.start()

    def countdown_html(self, client, url):
        html = client.get(url).content.decode()
        return html.split('class="countdown"', 1)[1].split("</div>", 1)[0]

    def test_refresh_midway(self):
        self.open(1, 60)
        self.clock.advance(20)
        html = self.countdown_html(self.student_client(1), reverse("student_buzzer"))
        self.assertIn('data-phase="normal"', html)
        self.assertIn(">00:40<", html)

    def test_refresh_with_three_seconds_left(self):
        self.open(1, 60)
        self.clock.advance(57)
        for client, url in ((self.student_client(1), reverse("student_buzzer")),
                            (self.teacher_client(), reverse("teacher_activity"))):
            html = self.countdown_html(client, url)
            self.assertIn('data-phase="urgent"', html)
            self.assertIn(">00:03<", html)

    def test_five_seconds_is_urgent_from_start(self):
        self.open(1, 5)
        html = self.countdown_html(self.student_client(1), reverse("student_buzzer"))
        self.assertIn('data-phase="urgent"', html)
        self.assertIn(">00:05<", html)

    def test_expired_texts(self):
        """歸零後、尚未結算前：學生「時間到，等待結果」、老師「時間到，結算中」（倒數元件的屬性）。"""
        self.open(1, 10)
        student_html = self.countdown_html(self.student_client(1), reverse("student_buzzer"))
        teacher_html = self.countdown_html(self.teacher_client(), reverse("teacher_activity"))
        self.assertIn(f'data-expired-text="{STUDENT_EXPIRED_TEXT}"', student_html)
        self.assertIn(f'data-expired-text="{TEACHER_EXPIRED_TEXT}"', teacher_html)
        state = countdown_state(T0, T0, TEACHER_EXPIRED_TEXT)
        self.assertEqual((state["text"], state["phase"]), ("時間到，結算中", EXPIRED))
