"""學生送出（tasks 5.1；student-buzzer spec；design D6）。"""

from accounts.models import User
from activities import services
from activities.models import Submission
from core.errors import UserErrorException

from .helpers import ActivityTestCase, group, single


class SubmitTests(ActivityTestCase):
    questions = [single("單題"), single("第二題"), group("題幹", "小題一", "小題二")]

    def setUp(self):
        super().setUp()
        self.activity = self.start()

    def rejected(self, call):
        with self.assertRaises(UserErrorException) as ctx:
            call()
        return ctx.exception

    def test_submit_success(self):
        """「送出成功」：記錄組別、學生、時間與順位；答案去除前後空白，換行與特殊字元保留。"""
        self.open(1)
        self.clock.advance(2)
        submission = self.submit(2, 1, "  第一行\n<b>&第二行</b>\t ")
        self.assertEqual((submission.group_number, submission.student, submission.rank), (2, self.student(2), 1))
        self.assertEqual(submission.received_at, self.clock.current)
        self.assertEqual(submission.parts.get().answer, "第一行\n<b>&第二行</b>")

    def test_blank_answer(self):
        """「空白答案」：拒絕且本組仍可再送出。"""
        self.open(1)
        exc = self.rejected(lambda: self.submit(2, 1, " 　\n "))
        self.assertEqual((exc.error.message, exc.error.hint), ("答案不可為空", "請輸入內容後再送出"))
        self.assertFalse(Submission.objects.exists())
        self.submit(2, 1, "修正後")

    def test_length_boundary(self):
        """「字數邊界」：500 字接受、501 字拒絕（中英文各算 1 字）。"""
        self.open(1)
        exc = self.rejected(lambda: self.submit(1, 1, "答" * 250 + "a" * 251))
        self.assertEqual((exc.error.message, exc.error.hint), ("答案最多 500 字，目前 501 字", "請精簡後再送出"))
        self.submit(1, 1, "答" * 250 + "a" * 250)
        self.assertEqual(len(Submission.objects.get().parts.get().answer), 500)

    def test_group_question_part_blank(self):
        """「題組有小題空白」：整筆被拒，指出小題。"""
        self.open(3)
        exc = self.rejected(lambda: self.submit(1, 3, "只填一", ""))
        self.assertEqual(exc.error.message, "第（2）小題答案不可為空")
        self.assertEqual(exc.details, {"part": 1})
        exc = self.rejected(lambda: self.submit(1, 3, "一", "長" * 501))
        self.assertEqual(exc.error.message, "第（2）小題答案最多 500 字，目前 501 字")
        self.assertFalse(Submission.objects.exists())

    def test_group_question_success(self):
        """「題組送出成功」：依小題分別保存。"""
        self.open(3)
        submission = self.submit(1, 3, "答一", "答二")
        self.assertEqual(list(submission.parts.values_list("part_index", "answer")), [(0, "答一"), (1, "答二")])

    def test_wrong_answer_count(self):
        self.open(3)
        exc = self.rejected(lambda: self.submit(1, 3, "只有一個"))
        self.assertEqual(exc.error.message, "答案格式不正確")

    def test_submit_after_manual_close(self):
        """「結束瞬間才送出」。"""
        self.open(1)
        self.close(1)
        exc = self.rejected(lambda: self.submit(1, 1, "太晚"))
        self.assertEqual((exc.error.message, exc.error.hint), ("本題搶答已結束，無法再送出答案", "請查看本題結果"))

    def test_submit_exactly_at_end_time(self):
        """結束時間點當下抵達的送出被拒絕，並在同時結算為時間到。"""
        self.open(1, 10)
        self.clock.advance(9.999)
        self.submit(1, 1, "剛好趕上")
        self.clock.advance(0.001)
        exc = self.rejected(lambda: self.submit(2, 1, "剛好結束"))
        self.assertEqual(exc.error.message, "本題搶答已結束，無法再送出答案")
        self.assertEqual(self.q(1).rounds.get().closed_reason, "TIME_UP")
        self.assertEqual(Submission.objects.count(), 1)

    def test_activity_ended(self):
        """「活動已結束」。"""
        self.open(1)
        services.end_activity(self.teacher)
        exc = self.rejected(lambda: self.submit(1, 1, "答案"))
        self.assertEqual((exc.error.message, exc.error.hint), ("活動已結束", "感謝參與"))

    def test_no_activity(self):
        services.end_activity(self.teacher)
        self.activity.delete()
        exc = self.rejected(lambda: services.submit_answer(self.student(1), 1, None, ["答案"]))
        self.assertEqual(exc.error.message, "目前沒有進行中的活動")

    def test_question_not_current(self):
        self.open(1)
        exc = self.rejected(lambda: self.submit(1, 2, "答案"))
        self.assertEqual((exc.error.message, exc.error.hint), ("此題目目前未開放作答", "請等待老師開放題目"))
        exc = self.rejected(lambda: services.submit_answer(self.student(1), 999999, None, ["答案"]))
        self.assertEqual(exc.error.message, "此題目目前未開放作答")

    def test_waiting_phase(self):
        exc = self.rejected(lambda: self.submit(1, 1, "答案"))
        self.assertEqual(exc.error.message, "此題目目前未開放作答")

    def test_ungrouped_student(self):
        """「未分組學生開啟作答中的題目」：送出被拒。"""
        self.open(1)
        User.objects.filter(pk=self.student(1).pk).update(group_number=None)
        exc = self.rejected(lambda: self.submit(1, 1, "答案"))
        self.assertEqual((exc.error.message, exc.error.hint), ("你尚未被分配到組別", "請聯絡老師"))

    def test_group_taken_from_account_not_request(self):
        """所屬組別由伺服器依帳號查出（表單沒有組別欄位可以偽造）。"""
        self.open(1)
        User.objects.filter(pk=self.student(1).pk).update(group_number=3)
        submission = self.submit(1, 1, "答案")
        self.assertEqual(submission.group_number, 3)

    def test_second_submission_same_group(self):
        """「兩個分頁同時送出」：第二筆被拒。"""
        self.open(1)
        self.submit(2, 1, "第一筆")
        exc = self.rejected(lambda: self.submit(2, 1, "第二筆"))
        self.assertEqual(
            (exc.error.message, exc.error.hint), ("本組已送出過此題答案，每組每題只能送出一次", "送出後不可修改")
        )
        self.assertEqual(Submission.objects.get().parts.get().answer, "第一筆")

    def test_ranks_follow_acceptance_order(self):
        self.open(1)
        for number in (3, 1, 4, 2):
            self.clock.advance(0.5)
            self.submit(number, 1)
        self.assertEqual(list(Submission.objects.order_by("rank").values_list("group_number", "rank")),
                         [(3, 1), (1, 2), (4, 3), (2, 4)])

    def test_stale_round_number(self):
        self.open(1)
        exc = self.rejected(lambda: services.submit_answer(self.student(1), self.q(1).pk, "2", ["答案"]))
        self.assertEqual(exc.error.message, "本題搶答已結束，無法再送出答案")
        services.submit_answer(self.student(1), self.q(1).pk, "1", ["答案"])

    def test_next_question_starts_fresh(self):
        """「連續兩題」：第 2 題可以再送出。"""
        self.open(1)
        self.submit(2, 1, "第一題")
        self.close(1)
        self.open(2)
        self.assertEqual(self.submit(2, 2, "第二題").rank, 1)
