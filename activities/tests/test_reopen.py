"""重新開放與有效結果（activity-extras tasks 3.1～3.4；activity-control「重新開放已結束的題目」「輪次與作廢」；design D2、D3）。"""

from django.test import Client, TransactionTestCase
from django.urls import reverse

from activities import services
from activities.models import ActivityEvent, QuestionRound, Submission
from activities.views_model import teacher_view
from core.errors import UserErrorException
from core.testing import create_student, create_teacher, set_group_count

from .helpers import ActivityTestCase, make_groups, make_question_set
from .test_concurrency import run_together


class ReopenTestCase(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.activity = self.start()

    def reopen(self, position, seconds=60, confirmed=True):
        return services.reopen_question(self.teacher, self.q(position).pk, str(seconds), confirmed)

    def finish_first_round(self, *groups):
        """第 1 題第 1 輪：依序讓 groups 送出後手動結束。"""
        self.open(1)
        for number in groups:
            self.clock.advance(1)
            self.submit(number, 1, f"第一輪第 {number} 組")
        self.close(1)

    def assert_rejected(self, function, message, hint=None):
        with self.assertRaises(UserErrorException) as ctx:
            function()
        self.assertEqual(ctx.exception.error.message, message)
        if hint is not None:
            self.assertEqual(ctx.exception.error.hint, hint)


class ReopenServiceTests(ReopenTestCase):
    def test_reopen_first_question(self):
        """「重新開放第 1 題」：新輪次、新秒數、參與組別重新計算、活動作答中。"""
        self.finish_first_round(2)
        self.clock.advance(5)
        result = self.reopen(1, 30)
        question = self.q(1)
        self.assertEqual((question.status, question.current_round), ("ANSWERING", 2))
        self.assertEqual(result.round.number, 2)
        self.assertEqual(result.round.seconds, 30)
        self.assertEqual(result.round.opened_at, self.clock.current)
        self.assertEqual((result.round.ends_at - result.round.opened_at).total_seconds(), 30)
        self.assertEqual(list(result.round.participants.values_list("group_number", flat=True)), [1, 2, 3, 4])
        activity = services.open_activity()
        self.assertEqual((activity.phase, activity.current_question_id), ("ANSWERING", question.pk))

    def test_participants_recomputed(self):
        """重新開放時參與組別依當下重新計算：新組別有成員就列入。"""
        self.finish_first_round()
        set_group_count(5)
        create_student("B1199", "新同學", group=5)
        result = self.reopen(1)
        self.assertIn(5, list(result.round.participants.values_list("group_number", flat=True)))

    def test_reopen_from_waiting(self):
        """等待開放時也能重新開放。"""
        self.finish_first_round()
        services.back_to_waiting(self.teacher)
        self.reopen(1)
        self.assertEqual(self.q(1).status, "ANSWERING")

    def test_not_confirmed(self):
        """「未確認的重新開放請求」：拒絕，結果不變。"""
        self.finish_first_round(2)
        self.assert_rejected(
            lambda: self.reopen(1, confirmed=False), "重新開放會取代本題目前的結果", "請確認後再送出"
        )
        self.assertEqual(self.q(1).status, "CLOSED")
        self.assertEqual(QuestionRound.objects.count(), 1)

    def test_reopen_not_closed_question(self):
        """「重新開放未結束的題目」：未開放的題目被拒。"""
        self.assert_rejected(lambda: self.reopen(3), "只有已結束的題目可以重新開放", "未開放的題目請按「開始搶答」")
        self.assertEqual(self.q(3).status, "NOT_OPENED")

    def test_invalid_seconds(self):
        """「重新開放的秒數不合法」：4、601、六十都被拒，題目仍已結束。"""
        self.finish_first_round()
        for raw in ("4", "601", "六十"):
            with self.subTest(raw=raw):
                self.assert_rejected(lambda: self.reopen(1, raw), "作答秒數須為 5～600 的整數")
                self.assertEqual(self.q(1).status, "CLOSED")

    def test_reopen_another_while_answering(self):
        """「作答中重新開放另一題」：拒絕，兩題都不變。"""
        self.finish_first_round(2)
        self.open(2)
        self.assert_rejected(lambda: self.reopen(1), "目前第 2 題作答中，請先結束搶答再開放其他題目")
        self.assertEqual(self.q(1).status, "CLOSED")
        self.assertEqual(services.question_result(self.q(1)).winner.group_number, 2)
        self.assertEqual(self.q(2).status, "ANSWERING")

    def test_reopen_after_activity_ended(self):
        """「活動結束後再操作」：重新開放被拒。"""
        self.finish_first_round()
        services.end_activity(self.teacher)
        with self.assertRaises(UserErrorException) as ctx:
            services.reopen_question(self.teacher, self.q(1, self.activity).pk, "60", True)
        self.assertEqual(ctx.exception.error.message, "活動已結束")

    def test_double_reopen_is_idempotent(self):
        """連點重新開放：只開一輪，結束時間點不變，視為成功。"""
        self.finish_first_round()
        first = self.reopen(1)
        self.clock.advance(1)
        second = self.reopen(1)
        self.assertTrue(second.already)
        self.assertEqual(second.round.pk, first.round.pk)
        self.assertEqual(second.round.ends_at, first.round.ends_at)
        self.assertEqual(QuestionRound.objects.count(), 2)
        self.assertEqual(ActivityEvent.objects.filter(type="QUESTION_REOPENED").count(), 1)

    def test_reopen_event(self):
        """「重新開放與重新啟動的事件」的前半：秒數與被取代的成功組號，不含答案。"""
        self.finish_first_round(2)
        self.reopen(1, 30)
        event = ActivityEvent.objects.filter(type="QUESTION_REOPENED").get()
        self.assertEqual((event.actor_id, event.question.position, event.detail), (self.teacher.pk, 1, "30;2"))
        self.assertNotIn("第一輪", str(list(ActivityEvent.objects.values())))

    def test_reopen_event_without_winner(self):
        self.finish_first_round()
        self.reopen(1, 45)
        self.assertEqual(ActivityEvent.objects.get(type="QUESTION_REOPENED").detail, "45;-")

    def test_groups_can_submit_again(self):
        """student-buzzer「重新開放後可再送出」：上一輪已送出的組別可再送出一次。"""
        self.finish_first_round(2)
        self.reopen(1)
        submission = self.submit(2, 1, "第二輪")
        self.assertEqual((submission.round.number, submission.rank), (2, 1))
        with self.assertRaises(UserErrorException) as ctx:
            self.submit(2, 1, "又一次")
        self.assertEqual(ctx.exception.error.message, "本組已送出過此題答案，每組每題只能送出一次")

    def test_stale_round_form_is_rejected(self):
        """畫面還停在第 1 輪的作答表單時送出：視為該輪已結束。"""
        self.finish_first_round()
        self.reopen(1)
        question = self.q(1)
        with self.assertRaises(UserErrorException) as ctx:
            services.submit_answer(self.student(1), question.pk, "1", ["舊畫面"])
        self.assertEqual(ctx.exception.error.message, "本題搶答已結束，無法再送出答案")


class VoidingTests(ReopenTestCase):
    def reopen_and_submit(self):
        self.finish_first_round(2)
        self.reopen(1, 10)
        self.submit(3, 1, "第二輪第 3 組")

    def assert_voided_after_close(self, reason):
        rounds = {r.number: r for r in QuestionRound.objects.all()}
        self.assertTrue(rounds[1].voided)
        self.assertFalse(rounds[2].voided)
        self.assertEqual(rounds[2].closed_reason, reason)
        # 作廢的輪次與其送出仍保存
        self.assertEqual(Submission.objects.filter(round=rounds[1]).count(), 1)
        result = services.question_result(self.q(1, self.activity))
        self.assertEqual(result.round.number, 2)
        self.assertEqual(result.winner.group_number, 3)

    def test_manual_close_voids_old_round(self):
        """「重新開放後只有新一輪有效」：手動結束。"""
        self.reopen_and_submit()
        self.close(1)
        self.assert_voided_after_close("MANUAL")

    def test_time_up_voids_old_round(self):
        self.reopen_and_submit()
        self.clock.advance(10)
        services.close_if_due()
        self.assert_voided_after_close("TIME_UP")

    def test_activity_end_voids_old_round(self):
        self.reopen_and_submit()
        services.end_activity(self.teacher)
        self.assert_voided_after_close("ACTIVITY_ENDED")

    def test_first_round_close_voids_nothing(self):
        self.finish_first_round(2)
        self.assertFalse(QuestionRound.objects.get().voided)

    def test_winners_only_from_new_round(self):
        self.reopen_and_submit()
        self.close(1)
        self.assertEqual(services.winners_by_question(self.activity), {self.q(1).pk: 3})

    def test_reopen_twice(self):
        """重新開放次數不設上限：每次結束都只留下最新一輪有效。"""
        self.reopen_and_submit()
        self.close(1)
        self.reopen(1)
        self.submit(4, 1, "第三輪")
        self.close(1)
        self.assertEqual(
            list(QuestionRound.objects.order_by("number").values_list("number", "voided")),
            [(1, True), (2, True), (3, False)],
        )
        self.assertEqual(services.winner_of(self.q(1)), 4)


class ValidResultWhileReopenedTests(ReopenTestCase):
    """「重新開放作答中不提供結果」（design D3）。"""

    def setUp(self):
        super().setUp()
        self.finish_first_round(2)
        self.open(2)
        self.close(2)
        self.reopen(1)

    def test_no_result_while_answering(self):
        question = self.q(1)
        self.assertIsNone(services.question_result(question))
        self.assertNotIn(question.pk, services.winners_by_question(self.activity))
        # 第 1 輪此時尚未作廢
        self.assertFalse(QuestionRound.objects.get(question=question, number=1).voided)

    def test_question_list_and_progress(self):
        view = teacher_view()
        row = next(q for q in view["questions"] if q["id"] == self.q(1).pk)
        self.assertEqual(row["status_text"], "作答中")
        self.assertFalse(row["viewable"])
        self.assertEqual((view["done"], view["total"]), (1, 6))

    def test_result_endpoint_returns_404(self):
        response = self.teacher_client().get(reverse("activity_question_result", args=[self.q(1).pk]))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.json(response)["error"]["message"], "這一題還沒有結果")


class ConcurrentReopenTests(TransactionTestCase):
    def setUp(self):
        self.teacher = create_teacher()
        make_question_set(self.teacher)
        make_groups(1, 1)
        services.start_activity(self.teacher)
        self.question = services.open_activity().questions.get(position=1)
        services.open_question(self.teacher, self.question.pk, "60")
        services.close_question(self.teacher, self.question.pk)

    def test_two_devices_reopen(self):
        """「兩個裝置同時重新開放」：只產生一個新輪次，兩者都沒有錯誤；連續 5 次。"""
        for attempt in range(5):
            with self.subTest(attempt=attempt):
                results = run_together(
                    [lambda: services.reopen_question(self.teacher, self.question.pk, "60", True) for _ in range(2)]
                )
                self.assertEqual([r for r in results if isinstance(r, Exception)], [])
                self.assertEqual(sorted(r.already for r in results), [False, True])
                self.assertEqual(len({r.round.pk for r in results}), 1)
                self.assertEqual(len({r.round.ends_at for r in results}), 1)
                self.assertEqual(QuestionRound.objects.filter(question=self.question, closed_at__isnull=True).count(), 1)
                services.close_question(self.teacher, self.question.pk)
        self.assertEqual(QuestionRound.objects.filter(question=self.question).count(), 6)
        self.assertEqual(QuestionRound.objects.filter(question=self.question, voided=False).count(), 1)


class ReopenEndpointTests(ReopenTestCase):
    """重新開放端點與結果對話框（activity-extras tasks 6.1、6.2；activity-monitor「查看已結束題目的結果」）。"""

    def setUp(self):
        super().setUp()
        self.client = self.teacher_client()

    def post_reopen(self, **data):
        response = self.client.post(reverse("activity_reopen"), data)
        return response.status_code, self.json(response)

    def dialog_html(self, position):
        response = self.client.get(reverse("activity_question_result", args=[self.q(position).pk]))
        self.assertEqual(response.status_code, 200)
        return self.json(response)["html"]

    def test_success_and_double_submit(self):
        self.finish_first_round(2)
        data = {"question": self.q(1).pk, "seconds": "60", "confirm": "1"}
        self.assertEqual(self.post_reopen(**data), (200, {"ok": True}))
        self.assertEqual(self.post_reopen(**data), (200, {"ok": True}))  # 連點
        self.assertEqual(QuestionRound.objects.count(), 2)

    def test_rejections(self):
        self.finish_first_round(2)
        status, body = self.post_reopen(question=self.q(1).pk, seconds="60")
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], {"message": "重新開放會取代本題目前的結果", "hint": "請確認後再送出"})
        status, body = self.post_reopen(question=self.q(1).pk, seconds="601", confirm="1")
        self.assertEqual((status, body["field"]), (400, "seconds"))
        status, body = self.post_reopen(question=self.q(3).pk, seconds="60", confirm="1")
        self.assertEqual((status, body["error"]["message"]), (409, "只有已結束的題目可以重新開放"))
        status, body = self.post_reopen(question="999999", seconds="60", confirm="1")
        self.assertEqual(status, 404)
        self.assertEqual(self.q(1).status, "CLOSED")

    def test_anonymous(self):
        self.finish_first_round()
        response = Client().post(reverse("activity_reopen"), {"question": self.q(1).pk, "confirm": "1"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.q(1).status, "CLOSED")

    def test_dialog_has_reopen_form_when_closed(self):
        """「從結果重新開放」：已結束時有秒數欄位、重新開放按鈕與確認文字。"""
        self.finish_first_round(2)
        html = self.dialog_html(1)
        self.assertIn(reverse("activity_reopen"), html)
        self.assertIn('name="confirm" value="1"', html)
        self.assertIn('name="seconds" value="60"', html)
        self.assertIn("重新開放</button>", html)
        self.assertIn("重新開放會取代第 1 題目前的結果（第 2 組搶答成功），確定重新開放？", html)

    def test_dialog_confirm_without_winner_and_in_waiting(self):
        """「取消重新開放」的確認文字（無人送出）；等待開放時也提供。"""
        self.finish_first_round()
        services.back_to_waiting(self.teacher)
        self.assertIn("重新開放會取代第 1 題目前的結果（無人送出），確定重新開放？", self.dialog_html(1))

    def test_dialog_without_reopen_while_answering(self):
        """「作答中查看前一題」：沒有重新開放。"""
        self.finish_first_round(2)
        self.open(2)
        html = self.dialog_html(1)
        self.assertIn("結束原因：手動結束", html)
        self.assertNotIn(reverse("activity_reopen"), html)

    def test_dialog_without_reopen_after_end(self):
        """「活動結束後只能查看」。"""
        self.finish_first_round(2)
        services.end_activity(self.teacher)
        html = self.dialog_html(1)
        self.assertNotIn(reverse("activity_reopen"), html)
        self.assertNotIn('name="seconds"', html)

    def test_new_result_replaces_old_on_pages(self):
        """新一輪結束後，老師清單、結果看板與學生揭曉都只顯示新一輪。"""
        self.finish_first_round(2)
        self.reopen(1)
        self.submit(3, 1, "第二輪第 3 組")
        self.close(1)
        teacher_html = self.teacher_state(self.client)["html"]
        self.assertIn("已結束・第 3 組搶答成功", teacher_html)
        self.assertNotIn("第一輪第 2 組", teacher_html)
        student = self.student_state(self.student_client(2))["html"]
        self.assertIn("第二輪第 3 組", student)
        self.assertNotIn("第一輪第 2 組", student)
        self.assertIn("本組未送出，搶答未成功", student)

    def test_students_see_blank_form_on_reopen(self):
        """student-buzzer「重新開放同一題」：空白作答區、沒有本組已送出。"""
        self.finish_first_round(2)
        client = self.student_client(2)
        self.assertIn("第 1 題結果", self.student_state(client)["html"])
        self.reopen(1)
        html = self.student_state(client)["html"]
        self.assertIn("送出答案", html)
        self.assertIn('name="round" value="2"', html)
        self.assertNotIn("本組已送出", html)
