"""輪詢端點、畫面資料與 session（tasks 2.4、6.1、9.1；live-sync、user-auth、student-buzzer spec；design D7、D9、D10）。"""

from datetime import timedelta

from django.conf import settings
from django.contrib.sessions.models import Session
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from activities.views_model import elapsed_text, student_view, teacher_view, version_of
from core.testing import login_student

from .helpers import T0, ActivityTestCase, group, single


class PollEndpointTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.start()

    def test_fields_and_version(self):
        """JSON 欄位；狀態不變時版本相同且省略 HTML，改變時版本不同。"""
        for client, poll in ((self.student_client(1), self.student_state), (self.teacher_client(), self.teacher_state)):
            with self.subTest(poll=poll.__name__):
                first = poll(client)
                self.assertEqual(set(first), {"version", "server_now", "html"})
                self.assertEqual(first["server_now"], int(self.clock.current.timestamp() * 1000))
                again = poll(client, first["version"])
                self.assertEqual(again["version"], first["version"])
                self.assertNotIn("html", again)
        student, teacher = self.student_client(1), self.teacher_client()
        s1, t1 = self.student_state(student), self.teacher_state(teacher)
        self.open(1)
        s2, t2 = self.student_state(student, s1["version"]), self.teacher_state(teacher, t1["version"])
        self.assertNotEqual(s2["version"], s1["version"])
        self.assertNotEqual(t2["version"], t1["version"])
        self.assertIn("送出答案", s2["html"])
        self.assertIn("已送出 0／4 組", t2["html"])

    def test_version_ignores_time(self):
        """倒數由前端計算：時間經過但資料不變時版本不變（不會打斷正在輸入的答案）。"""
        self.open(1, 60)
        client = self.student_client(1)
        first = self.student_state(client)
        self.clock.advance(20)
        self.assertEqual(self.student_state(client, first["version"]), {"version": first["version"],
                                                                         "server_now": first["server_now"] + 20000})

    def test_version_changes_on_submission(self):
        self.open(1)
        teacher = self.teacher_client()
        before = self.teacher_state(teacher)
        own = self.student_client(2)
        own_before = self.student_state(own)
        other = self.student_client(1)
        other_before = self.student_state(other)
        self.submit(2, 1, "答案")
        self.assertNotEqual(self.teacher_state(teacher, before["version"])["version"], before["version"])
        self.assertNotEqual(self.student_state(own, own_before["version"])["version"], own_before["version"])
        # 他組送出不改變本組的畫面資料（作答中的資訊隔離）
        self.assertEqual(self.student_state(other, other_before["version"])["version"], other_before["version"])

    def test_first_poll_after_time_up_returns_closed(self):
        self.open(1, 10)
        self.clock.advance(10)
        state = self.student_state(self.student_client(1))
        self.assertIn("第 1 題結果", state["html"])
        self.assertEqual(self.q(1).status, "CLOSED")

    def test_refresh_after_submission(self):
        """「已送出後重新整理」：回到作答中並顯示本組已送出與答案、剩餘時間。"""
        self.open(1, 60)
        self.submit(2, 1, "我們的答案")
        self.clock.advance(20)
        html = self.student_client(2).get(reverse("student_buzzer")).content.decode()
        self.assertIn("本組已送出", html)
        self.assertIn("我們的答案", html)
        self.assertIn(">00:40<", html)

    def test_teacher_new_device(self):
        """「老師換裝置」：直接呈現看板、剩餘時間、已送出組數與順位。"""
        self.open(1, 60)
        self.submit(3, 1)
        self.submit(1, 1)
        self.clock.advance(15)
        another = Client()
        another.force_login(self.teacher)
        html = another.get(reverse("teacher_activity")).content.decode()
        self.assertIn(">00:45<", html)
        self.assertIn("已送出 2／4 組", html)
        self.assertLess(html.index("第 1 名"), html.index("第 2 名"))
        self.assertIn("第 3 組", html.split("第 1 名", 1)[1].split("第 2 名", 1)[0])

    def test_teacher_selected_question_in_poll(self):
        state = self.json(self.teacher_client().get(reverse("activity_teacher_state"), {"q": self.q(4).pk}))
        self.assertIn('id="open-form-title">第 4 題</h3>', state["html"])

    def test_poll_fragment_has_no_csrf_token(self):
        self.open(1)
        for state in (self.student_state(self.student_client(1)), self.teacher_state(self.teacher_client())):
            self.assertNotIn("csrfmiddlewaretoken", state["html"])
        self.assertIn("no-store", self.student_client(1).get(reverse("student_buzzer_state"))["Cache-Control"])


class IsolationTests(ActivityTestCase):
    """student-buzzer「作答中的資訊隔離」、activity-monitor「監控資料只提供給老師」。"""

    questions = [single("題目"), group("題幹", "甲", "乙")]

    def test_student_poll_has_no_other_group_data_while_answering(self):
        """「作答中取得狀態」「學生取得活動資料」：第 1 組收到的內容沒有第 2 組的任何資料。"""
        self.start()
        self.open(1)
        self.clock.advance(2)
        self.submit(2, 1, "第二組的秘密答案")
        state = self.student_state(self.student_client(1))
        html = state["html"]
        for forbidden in ("第二組的秘密答案", "第 2 組", "學生2", "第 1 名", "名", "開放後", "送出者", "已送出"):
            self.assertNotIn(forbidden, html)
        view = student_view(self.student(1))
        self.assertIsNone(view["own"])
        self.assertNotIn("rows", view)

    def test_student_view_after_close_has_no_times_or_names(self):
        self.start()
        self.open(1)
        self.submit(2, 1, "答案")
        self.close(1)
        view = student_view(self.student(1))
        self.assertEqual(view["rows"], [{"rank": 1, "group_name": "第 2 組", "is_own": False,
                                         "answers": [{"part_label": None, "answer": "答案", "key": view["rows"][0]["answers"][0]["key"]}]}])
        dumped = str(view)
        for forbidden in ("學生2", "received", "elapsed", "student"):
            self.assertNotIn(forbidden, dumped)


class ViewModelTests(ActivityTestCase):
    def test_elapsed_rounding(self):
        """送出時間四捨五入到 0.1 秒。"""
        cases = [(3.2, "3.2"), (3.249, "3.2"), (3.25, "3.3"), (0.04, "0.0"), (0.05, "0.1"), (59.96, "60.0")]
        for seconds, text in cases:
            with self.subTest(seconds=seconds):
                self.assertEqual(elapsed_text(T0, T0 + timedelta(seconds=seconds)), text)

    def test_current_activity_rules(self):
        """目前活動：沒有活動 → 開始面板；進行中 → 狀態；最近一場已結束 → 摘要＋開始新活動。"""
        self.assertEqual(teacher_view()["state"], "IDLE")
        self.assertNotIn("summary", teacher_view())
        self.assertEqual(student_view(self.student(1))["state"], "NO_ACTIVITY")
        self.start()
        self.assertEqual(teacher_view()["state"], "WAITING")
        self.assertEqual(student_view(self.student(1))["state"], "WAITING")
        from activities import services

        services.end_activity(self.teacher)
        view = teacher_view()
        self.assertEqual((view["state"], view["start"]["button_label"]), ("IDLE", "開始新活動"))
        self.assertIn("summary", view)
        self.assertEqual(student_view(self.student(1))["state"], "ENDED")

    def test_version_is_stable(self):
        self.start()
        self.assertEqual(version_of(teacher_view()), version_of(teacher_view()))


class SessionTests(ActivityTestCase):
    """輪詢不算操作（user-auth「閒置逾時」；tasks 2.4）。使用真正的登入（資料庫 session）。"""

    def setUp(self):
        super().setUp()
        self.start()
        self.client = Client()
        login_student(self.client, self.student(1).account)
        self.key = self.client.cookies[settings.SESSION_COOKIE_NAME].value

    def expire_date(self):
        return Session.objects.get(session_key=self.key).expire_date

    def set_expire_date(self, value):
        Session.objects.filter(session_key=self.key).update(expire_date=value)

    def test_poll_does_not_extend_session_but_pages_do(self):
        earlier = timezone.now() + timedelta(minutes=30)
        self.set_expire_date(earlier)
        response = self.client.get(reverse("student_buzzer_state"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.expire_date(), earlier)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)  # 不重設 cookie
        response = self.client.get(reverse("student_buzzer"))
        self.assertGreater(self.expire_date(), earlier + timedelta(minutes=60))
        self.assertIn(settings.SESSION_COOKIE_NAME, response.cookies)

    def test_submit_extends_session(self):
        self.open(1)
        earlier = timezone.now() + timedelta(minutes=30)
        self.set_expire_date(earlier)
        response = self.client.post(reverse("student_buzzer_submit"), {"question": self.q(1).pk, "answer_0": "答案"})
        self.assertEqual(response.status_code, 200)
        self.assertGreater(self.expire_date(), earlier + timedelta(minutes=60))

    def test_open_buzzer_page_without_operations(self):
        """「開著搶答頁但沒有操作」：閒置超過逾時後，輪詢回 401 與登入頁網址。"""
        self.set_expire_date(timezone.now() - timedelta(seconds=1))
        response = self.client.get(reverse("student_buzzer_state"))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.json(response)["login_url"], reverse("login"))
        # 再操作任何需要登入的功能會被導向登入頁
        self.assertRedirects(self.client.get(reverse("student_buzzer")), reverse("login"))

    def test_teacher_poll_also_idle_neutral(self):
        teacher = Client()
        from core.testing import login_teacher

        login_teacher(teacher)
        key = teacher.cookies[settings.SESSION_COOKIE_NAME].value
        earlier = timezone.now() + timedelta(minutes=30)
        Session.objects.filter(session_key=key).update(expire_date=earlier)
        teacher.get(reverse("activity_teacher_state"))
        self.assertEqual(Session.objects.get(session_key=key).expire_date, earlier)

    def test_wrong_role_poll_is_403(self):
        response = self.client.get(reverse("activity_teacher_state"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.json(response)["error"]["message"], "此功能僅限老師使用")
        teacher = self.teacher_client()
        response = teacher.get(reverse("student_buzzer_state"))
        self.assertEqual(self.json(response)["error"]["message"], "此頁僅限學生使用")
