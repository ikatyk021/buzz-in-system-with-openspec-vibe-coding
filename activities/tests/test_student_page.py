"""學生首頁的入口與搶答頁（tasks 8.1～8.3；student-buzzer、group-management spec）。"""

from django.test import Client
from django.urls import reverse

from accounts.models import User
from activities import services
from activities.models import Submission
from core.testing import create_student, set_group_count

from .helpers import ActivityTestCase, group, single


class StudentHomeEntryTests(ActivityTestCase):
    def test_grouped_student_can_enter(self):
        """「已分組可進入搶答」。"""
        client = self.student_client(3)
        html = client.get(reverse("student_home")).content.decode()
        self.assertIn("你在第 3 組", html)
        self.assertIn(f'href="{reverse("student_buzzer")}">進入搶答</a>', html)
        self.assertEqual(client.get(reverse("student_buzzer")).status_code, 200)

    def test_ungrouped_student_has_no_button(self):
        """「尚未分組」：沒有「進入搶答」。"""
        client = Client()
        client.force_login(create_student("B1999", "新同學"))
        html = client.get(reverse("student_home")).content.decode()
        self.assertIn("尚未分組", html)
        self.assertNotIn("進入搶答", html)

    def test_groups_not_open(self):
        """「老師尚未開放分組」仍正確，也沒有按鈕。"""
        User.objects.students().update(group_number=None)
        set_group_count(0)
        html = self.student_client(1).get(reverse("student_home")).content.decode()
        self.assertIn("老師尚未開放分組", html)
        self.assertNotIn("進入搶答", html)


class BuzzerPageTests(ActivityTestCase):
    questions = [single("第一題的題目"), single("第二題"), group("共同題幹", "小題甲", "小題乙")]

    def page(self, group_number=1, client=None):
        return (client or self.student_client(group_number)).get(reverse("student_buzzer")).content.decode()

    def test_student_opens_page(self):
        """「學生開啟搶答頁」：共用頁首＋課堂搶答、第 2 組、回學生首頁。"""
        html = self.page(2)
        self.assertIn('class="site-header"', html)
        self.assertIn("修改密碼", html)
        self.assertIn("登出", html)
        self.assertIn("課堂搶答", html)
        self.assertIn('<span class="team-chip">第 2 組</span>', html)
        self.assertIn(f'href="{reverse("student_home")}">回學生首頁</a>', html)
        self.assertIn("no-store", self.student_client(2).get(reverse("student_buzzer"))["Cache-Control"])

    def test_teacher_opens_page(self):
        """「老師開啟搶答頁」：此頁僅限學生使用。"""
        response = self.teacher_client().get(reverse("student_buzzer"))
        self.assertContains(response, "此頁僅限學生使用", status_code=403)

    def test_anonymous(self):
        self.assertRedirects(Client().get(reverse("student_buzzer")), reverse("login"))

    def test_no_activity(self):
        """「沒有進行中的活動」。"""
        self.assertIn("目前沒有進行中的活動，請等待老師開始", self.page())

    def test_waiting(self):
        """「等待開放」：沒有作答區。"""
        self.start()
        html = self.page()
        self.assertIn("等待老師開放題目", html)
        self.assertNotIn("<textarea", html)

    def test_question_open(self):
        """「題目開放」：第 1 題、題目文字、剩餘時間與作答區、送出後不可修改、字數。"""
        self.start()
        self.open(1, 60)
        html = self.page()
        self.assertIn("第 1 題", html)
        self.assertIn("第一題的題目", html)
        self.assertIn("剩餘時間", html)
        self.assertIn(">01:00<", html)
        self.assertEqual(html.count("<textarea"), 1)
        self.assertIn('name="answer_0"', html)
        self.assertIn("送出後不可修改", html)
        self.assertIn("0／500 字", html)
        self.assertIn("送出答案", html)

    def test_group_question_has_box_per_part(self):
        self.start()
        self.open(3)
        html = self.page()
        self.assertIn("第 3 題（題組）", html)
        self.assertIn("共同題幹", html)
        self.assertEqual(html.count("<textarea"), 2)
        for text in ("（1）", "小題甲", "（2）", "小題乙"):
            self.assertIn(text, html)

    def test_after_own_submission(self):
        """送出後：本組已送出與答案，沒有作答區，仍有倒數（「已送出仍看到倒數」）。"""
        self.start()
        self.open(1, 60)
        self.submit(2, 1, "我們的答案")
        self.clock.advance(30)
        html = self.page(2)
        self.assertIn("本組已送出", html)
        self.assertIn("我們的答案", html)
        self.assertNotIn("<textarea", html)
        self.assertIn(">00:30<", html)
        # 其他組的畫面不受影響
        self.assertEqual(self.page(1).count("<textarea"), 1)

    def test_activity_ended(self):
        """「活動結束」：沒有作答區。"""
        self.start()
        self.open(1)
        services.end_activity(self.teacher)
        html = self.page()
        self.assertIn("活動已結束，感謝參與", html)
        self.assertNotIn("<textarea", html)

    def test_ungrouped_student(self):
        """「未分組學生開啟作答中的題目」。"""
        self.start()
        self.open(1)
        User.objects.filter(pk=self.student(1).pk).update(group_number=None)
        html = self.page(1)
        self.assertIn("你尚未被分配到組別，請聯絡老師", html)
        self.assertIn('<span class="team-chip">尚未分組</span>', html)
        self.assertNotIn("<textarea", html)

    def test_reveal_ranks(self):
        """「揭曉順位」：依序 1 第 2 組（搶答成功）、2 第 1 組、3 第 3 組；本組結果；不含送出時間與送出者。"""
        self.start()
        self.open(1)
        for n in (2, 1, 3):
            self.clock.advance(1)
            self.submit(n, 1, f"第{n}組的答案")
        self.close(1)
        html = self.page(2)
        self.assertIn("本組搶答成功", html)
        rows = html.split('class="group-rows"', 1)[1]
        self.assertLess(rows.index("第 2 組"), rows.index("第 1 組"))
        self.assertLess(rows.index("第 1 組"), rows.index("第 3 組"))
        self.assertIn("搶答成功", rows.split("第 1 組", 1)[0])
        for n in (1, 2, 3):
            self.assertIn(f"第{n}組的答案", rows)
        region = html.split("data-live-region", 1)[1]  # 頁首有登入者自己的姓名，只檢查內容區
        for forbidden in ("開放後", "送出者", "學生1", "學生2", "學生3"):
            self.assertNotIn(forbidden, region)
        self.assertIn("本組未成功", self.page(1))
        self.assertIn("本組未成功", self.page(3))

    def test_own_group_not_submitted(self):
        """「本組未送出」：順位列表中沒有第 4 組。"""
        self.start()
        self.open(1)
        self.submit(1, 1)
        self.close(1)
        html = self.page(4)
        self.assertIn("本組未送出，搶答未成功", html)
        self.assertNotIn("第 4 組</span>\n", html.split('class="group-rows"', 1)[1])

    def test_nobody_submitted(self):
        """「無人送出」。"""
        self.start()
        self.open(1, 5)
        self.clock.advance(5)
        self.assertIn("本題無組別送出答案", self.page())

    def test_two_questions_in_a_row(self):
        """「連續兩題」：第 2 題是空白作答區。"""
        self.start()
        self.open(1)
        self.submit(2, 1, "第一題答案")
        self.close(1)
        self.open(2)
        html = self.page(2)
        self.assertIn("第 2 題", html)
        self.assertEqual(html.count("<textarea"), 1)
        self.assertNotIn("本組已送出", html)
        self.assertNotIn("第一題答案", html)
        self.assertIn('data-keep="q', html)
        self.assertIn(f'data-keep="q{self.q(2).pk}-r1-p0"', html)


class SubmitEndpointTests(ActivityTestCase):
    questions = [single("單題"), group("題幹", "甲", "乙")]

    def setUp(self):
        super().setUp()
        self.start()

    def post(self, group_number, position, *answers, **extra):
        data = {"question": self.q(position).pk, "round": "1"}
        data.update({f"answer_{i}": a for i, a in enumerate(answers)})
        data.update(extra)
        response = self.student_client(group_number).post(reverse("student_buzzer_submit"), data)
        return response.status_code, self.json(response)

    def test_success_response_has_no_rank(self):
        """送出成功只回「本組已送出」，不含順位（「作答中取得狀態」的送出部分）。"""
        self.open(1)
        self.submit(2, 1)
        status, body = self.post(3, 1, "第三組")
        self.assertEqual((status, body), (200, {"ok": True, "message": "本組已送出"}))
        self.assertNotIn("rank", str(body))
        self.assertEqual(Submission.objects.get(group_number=3).rank, 2)

    def test_errors(self):
        self.open(2)
        status, body = self.post(1, 2, "甲", "")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], {"message": "第（2）小題答案不可為空", "hint": "請輸入內容後再送出"})
        self.assertEqual(body["details"], {"part": 1})
        self.assertEqual(self.post(1, 2, "甲", "乙")[0], 200)
        status, body = self.post(1, 2, "甲", "乙")
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["message"], "本組已送出過此題答案，每組每題只能送出一次")
        status, body = self.post(2, 1, "不是目前的題目")
        self.assertEqual((status, body["error"]["message"]), (409, "此題目目前未開放作答"))

    def test_group_field_is_ignored(self):
        self.open(1)
        self.post(1, 1, "答案", group="4")
        self.assertEqual(list(Submission.objects.values_list("group_number", flat=True)), [1])

    def test_teacher_and_anonymous_rejected(self):
        self.open(1)
        response = self.teacher_client().post(reverse("student_buzzer_submit"), {"question": self.q(1).pk})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.json(response)["error"]["message"], "此頁僅限學生使用")
        response = Client().post(reverse("student_buzzer_submit"), {"question": self.q(1).pk})
        self.assertEqual(response.status_code, 401)
        self.assertFalse(Submission.objects.exists())
