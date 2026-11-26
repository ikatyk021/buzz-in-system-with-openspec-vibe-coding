"""各組在線人數（activity-extras tasks 5.1、5.2；activity-monitor「各組在線人數」「監控資料只提供給老師」、
activity-control「開始活動面板」；design D6、D7）。"""

from django.urls import reverse

from accounts.models import User
from activities import presence, services
from activities.views_model import teacher_view

from .helpers import ActivityTestCase


class PresenceRuleTests(ActivityTestCase):
    group_sizes = (2, 1)

    def test_online_within_five_seconds(self):
        """4.9 秒內在線，滿 5 秒離線。"""
        presence.touch(self.student(1))
        self.clock.advance(4.9)
        self.assertEqual(presence.online_by_group(), {1: 1})
        self.clock.advance(0.1)
        self.assertEqual(presence.online_by_group(), {})

    def test_same_student_counts_once(self):
        """「同一學生多個分頁」：兩個分頁（多次請求）只算 1 人。"""
        presence.touch(self.student(1))
        self.clock.advance(0.5)
        presence.touch(self.student(1))
        self.assertEqual(presence.online_by_group(), {1: 1})
        presence.touch(self.student(1, member=1))
        self.assertEqual(presence.online_by_group(), {1: 2})

    def test_counted_by_current_group(self):
        """依學生目前的組別計數：改組後算在新組；未分組不計入。"""
        presence.touch(self.student(1))
        presence.touch(self.student(2))
        User.objects.filter(pk=self.student(1).pk).update(group_number=2)
        self.assertEqual(presence.online_by_group(), {2: 2})
        User.objects.filter(pk=self.student(2).pk).update(group_number=None)
        self.assertEqual(presence.online_by_group(), {2: 1})

    def test_pages_and_polls_touch(self):
        """學生搶答頁與學生輪詢會記錄在線；老師畫面與學生首頁不會。"""
        client = self.student_client(2)
        client.get(reverse("student_home"))
        self.teacher_client().get(reverse("teacher_activity"))
        self.assertEqual(presence.online_by_group(), {})
        client.get(reverse("student_buzzer"))
        self.assertEqual(presence.online_by_group(), {2: 1})
        self.clock.advance(5)
        self.assertEqual(presence.online_by_group(), {})
        self.student_state(client)
        self.assertEqual(presence.online_by_group(), {2: 1})


class StartPanelPresenceTests(ActivityTestCase):
    group_sizes = (1, 1, 1)

    def test_start_panel(self):
        """「條件齊全」：第 1 組在線 1，其他組在線 0。"""
        presence.touch(self.student(1))
        response = self.teacher_client().get(reverse("teacher_activity"))
        self.assertContains(response, "第 1 組：1 人（在線 1）")
        self.assertContains(response, "第 2 組：1 人（在線 0）")
        self.assertContains(response, "第 3 組：1 人（在線 0）")

    def test_update_without_reload(self):
        """「學生進入搶答頁後在線人數更新」：老師輪詢的版本改變並顯示新的在線人數。"""
        teacher = self.teacher_client()
        before = self.teacher_state(teacher)
        self.assertIn("第 2 組：1 人（在線 0）", before["html"])
        self.student_state(self.student_client(2))
        after = self.teacher_state(teacher, before["version"])
        self.assertNotEqual(after["version"], before["version"])
        self.assertIn("第 2 組：1 人（在線 1）", after["html"])
        # 沒有變化時版本相同、省略 HTML
        again = self.teacher_state(teacher, after["version"])
        self.assertEqual(again["version"], after["version"])
        self.assertNotIn("html", again)

    def test_after_activity_ended(self):
        services.start_activity(self.teacher)
        services.end_activity(self.teacher)
        presence.touch(self.student(3))
        self.assertIn("第 3 組：1 人（在線 1）", self.teacher_state(self.teacher_client())["html"])


class BoardPresenceTests(ActivityTestCase):
    group_sizes = (2, 1)

    def setUp(self):
        super().setUp()
        self.start()

    def test_open_and_close_buzzer_page(self):
        """「開啟與關閉搶答頁」：第 1 組在線 1／2、第 2 組離線；關閉 5 秒後第 1 組離線。"""
        self.open(1)
        self.student_state(self.student_client(1))
        html = self.teacher_state(self.teacher_client())["html"]
        self.assertIn("在線 1／2", html)
        self.assertIn("離線", html)
        self.clock.advance(5)
        html = self.teacher_state(self.teacher_client())["html"]
        self.assertNotIn("在線", html)
        self.assertEqual(html.count("離線"), 2)

    def test_two_tabs(self):
        """「同一學生多個分頁」：在線 1／2。"""
        self.open(1)
        self.student_state(self.student_client(1))
        self.student_state(self.student_client(1))
        self.assertIn("在線 1／2", self.teacher_state(self.teacher_client())["html"])

    def test_submitted_row_and_result_board(self):
        """「結果看板也顯示」：已送出與未送出的列都有在線人數。"""
        self.open(1)
        self.submit(2, 1, "答案")
        self.student_state(self.student_client(1))
        self.close(1)
        view = teacher_view()
        rows = view["result"]["rows"]
        self.assertEqual(rows[0]["presence"], {"online": 0, "members": 1})
        self.assertEqual(view["result"]["unsent"][0]["presence"], {"online": 1, "members": 2})
        html = self.teacher_state(self.teacher_client())["html"]
        self.assertIn("在線 1／2", html)
        self.assertIn("離線", html)

    def test_result_dialog_has_no_presence(self):
        """「查看前一題結果時不顯示」：結果對話框沒有在線或離線。"""
        self.open(1)
        self.close(1)
        self.open(2)
        self.student_state(self.student_client(1))
        response = self.teacher_client().get(reverse("activity_question_result", args=[self.q(1).pk]))
        html = self.json(response)["html"]
        self.assertNotIn("在線", html)
        self.assertNotIn("離線", html)

    def test_students_never_get_presence(self):
        """「學生取得活動資料」：學生的頁面與輪詢回應沒有任何組別的在線人數。"""
        self.open(1)
        other = self.student_client(2)
        self.student_state(other)
        client = self.student_client(1)
        for content in (client.get(reverse("student_buzzer")).content.decode(), self.student_state(client)["html"]):
            self.assertNotIn("在線", content)
            self.assertNotIn("離線", content)
        self.close(1)
        self.assertNotIn("在線", self.student_state(client)["html"])
