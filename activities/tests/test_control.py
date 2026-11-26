"""活動控制服務（tasks 4.1～4.5；activity-control spec；design D3～D5）。"""

from unittest import mock

from core.errors import UserErrorException
from activities import services
from activities.models import (
    Activity,
    ActivityEvent,
    ActivityQuestion,
    ActivityQuestionPart,
    QuestionRound,
    RoundParticipant,
)
from core.testing import create_student, set_group_count
from questions.models import QuestionSet

from .helpers import T0, ActivityTestCase, group, make_question_set, single


class StartActivityTests(ActivityTestCase):
    group_sizes = (1, 1, 1)
    questions = [single("單題一"), single("單題二"), group("共同題幹", "小題一", "小題二"), single("四"), single("五"), single("六")]

    def test_start_activity(self):
        """「開始活動」：進入等待開放，6 題依序列出且皆為未開放。"""
        activity = self.start()
        self.assertEqual(activity.phase, Activity.Phase.WAITING)
        questions = list(activity.questions.all())
        self.assertEqual([q.position for q in questions], [1, 2, 3, 4, 5, 6])
        self.assertTrue(all(q.status == "NOT_OPENED" and q.current_round == 0 for q in questions))
        group_q = activity.questions.get(position=3)
        self.assertEqual(group_q.kind, "GROUP")
        self.assertEqual(group_q.stem_text, "共同題幹")
        self.assertEqual(
            [(p.part_index, p.part_label, p.question_text) for p in group_q.parts.all()],
            [(0, "（1）", "小題一"), (1, "（2）", "小題二")],
        )

    def test_copies_writeback_target_and_answer_cells(self):
        activity = self.start()
        qs = self.question_set
        self.assertEqual(
            (activity.spreadsheet_id, activity.spreadsheet_title, activity.sheet_id, activity.sheet_title, activity.source_url),
            (qs.spreadsheet_id, qs.spreadsheet_title, qs.sheet_id, qs.sheet_title, qs.source_url),
        )
        copied = [
            (p.question.question_key, p.part_index, p.answer_cell)
            for p in ActivityQuestionPart.objects.filter(question__activity=activity).order_by("question__position", "part_index")
        ]
        source = [
            (s.question.question_key, s.part_index, s.answer_cell)
            for q in qs.questions.order_by("position")
            for s in q.slots.order_by("part_index")
        ]
        self.assertEqual(copied, source)

    def test_no_question_set(self):
        """「尚未匯入題目」：拒絕且不建立活動。"""
        QuestionSet.objects.all().delete()
        with self.assertRaises(UserErrorException) as ctx:
            self.start()
        self.assertEqual((ctx.exception.error.message, ctx.exception.error.hint), ("尚未匯入題目", "請先到題目管理匯入學習單"))
        self.assertFalse(Activity.objects.exists())

    def test_no_group_has_members(self):
        """「沒有組別有成員」：拒絕且不建立活動。"""
        from accounts.models import User

        User.objects.students().update(group_number=None)
        with self.assertRaises(UserErrorException) as ctx:
            self.start()
        self.assertEqual((ctx.exception.error.message, ctx.exception.error.hint), ("尚無任何組別有學生", "請先到組別管理分組"))
        self.assertFalse(Activity.objects.exists())

    def test_reimport_after_end_does_not_change_old_activity(self):
        """「結束後重新匯入不影響原活動」。"""
        activity = self.start()
        before = [
            (q.label, [(p.question_text, p.answer_cell) for p in q.parts.all()]) for q in activity.questions.all()
        ]
        services.end_activity(self.teacher)
        make_question_set(self.teacher, [single("新一"), single("新二"), single("新三"), single("新四")],
                          spreadsheet_title="另一份", sheet_title="分頁二", sheet_id=7)
        activity.refresh_from_db()
        after = [(q.label, [(p.question_text, p.answer_cell) for p in q.parts.all()]) for q in activity.questions.all()]
        self.assertEqual(after, before)
        self.assertEqual((activity.spreadsheet_title, activity.sheet_title, activity.sheet_id), ("期中複習", "學習單", 0))

    def test_copy_failure_leaves_nothing(self):
        """「複製失敗時不建立活動」：在複製小題途中注入例外。"""
        with mock.patch.object(ActivityQuestionPart.objects, "bulk_create", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.start()
        self.assertFalse(Activity.objects.exists())
        self.assertFalse(ActivityQuestion.objects.exists())
        self.assertFalse(ActivityQuestionPart.objects.exists())
        self.assertFalse(ActivityEvent.objects.exists())

    def test_second_start_is_rejected(self):
        """「兩個分頁同時開始活動」：第二次被拒，只有一場。"""
        self.start()
        with self.assertRaises(UserErrorException) as ctx:
            self.start()
        self.assertEqual(ctx.exception.error.message, "已有進行中的搶答活動")
        self.assertEqual(Activity.objects.count(), 1)

    def test_empty_groups_are_ignored_for_start(self):
        set_group_count(5)
        create_student("B1999", "未分組")
        self.start()  # 第 1–3 組有成員即可開始


class OpenQuestionTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.activity = self.start()

    def test_open_first_question(self):
        """「開放第 1 題」：進入作答中，結束時間點＝開放＋秒數。"""
        result = self.open(1, 60)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.phase, "ANSWERING")
        self.assertEqual(self.activity.current_question_id, result.question.pk)
        rnd = result.round
        self.assertEqual((rnd.number, rnd.seconds, rnd.opened_at), (1, 60, T0))
        self.assertEqual((rnd.ends_at - rnd.opened_at).total_seconds(), 60)
        self.assertEqual(self.q(1).status, "ANSWERING")
        self.assertEqual(self.q(1).current_round, 1)

    def test_default_seconds_when_field_missing(self):
        result = services.open_question(self.teacher, self.q(1).pk, None)
        self.assertEqual(result.round.seconds, 60)

    def test_invalid_seconds(self):
        """「秒數不合法」：題目仍為未開放。"""
        for raw in ["4", "601", "0", "-5", "60.5", "六十", "６０", "", "   ", " 60", "abc"]:
            with self.subTest(raw=raw), self.assertRaises(UserErrorException) as ctx:
                services.open_question(self.teacher, self.q(1).pk, raw)
            self.assertEqual(ctx.exception.error.message, "作答秒數須為 5～600 的整數")
            self.assertEqual(ctx.exception.error.hint, "例如 60")
            self.assertEqual(ctx.exception.field, "seconds")
        self.assertEqual(self.q(1).status, "NOT_OPENED")
        self.assertFalse(QuestionRound.objects.exists())

    def test_seconds_boundaries(self):
        """「秒數邊界」：5 與 600 都能開放。"""
        self.assertEqual(self.open(1, 5).round.seconds, 5)
        self.close(1)
        self.assertEqual(self.open(2, 600).round.seconds, 600)

    def test_empty_group_not_participating(self):
        """「空組不列入」：組數 4、第 4 組沒有成員 → 參與組別為 1–3。"""
        from accounts.models import User

        User.objects.filter(group_number=4).update(group_number=None)
        result = self.open(1)
        self.assertEqual(
            list(RoundParticipant.objects.filter(round=result.round).values_list("group_number", "member_count")),
            [(1, 1), (2, 1), (3, 1)],
        )

    def test_open_another_while_answering(self):
        """「作答中開放另一題」：拒絕且狀態不變。"""
        self.open(1)
        with self.assertRaises(UserErrorException) as ctx:
            self.open(2)
        self.assertEqual(ctx.exception.error.message, "目前第 1 題作答中，請先結束搶答再開放其他題目")
        self.assertEqual(self.q(2).status, "NOT_OPENED")
        self.assertEqual(services.open_activity().current_question.position, 1)

    def test_open_closed_question(self):
        """「開放已結束的題目」：一般開放被拒並提示改用重新開放，結果不變（activity-extras 修改訊息）。"""
        self.open(1)
        self.close(1)
        rounds_before = list(QuestionRound.objects.values_list("id", "closed_at", "closed_reason"))
        with self.assertRaises(UserErrorException) as ctx:
            self.open(1)
        self.assertEqual((ctx.exception.error.message, ctx.exception.error.hint), ("第 1 題已結束", "如需重答請使用「重新開放」"))
        self.assertEqual(list(QuestionRound.objects.values_list("id", "closed_at", "closed_reason")), rounds_before)

    def test_double_open_is_idempotent(self):
        """「連點開始搶答」：只開放一次，結束時間點不變。"""
        first = self.open(1, 60)
        self.clock.advance(1)
        second = self.open(1, 60)
        self.assertTrue(second.already)
        self.assertEqual(second.round.pk, first.round.pk)
        self.assertEqual(second.round.ends_at, first.round.ends_at)
        self.assertEqual(QuestionRound.objects.count(), 1)
        self.assertEqual(ActivityEvent.objects.filter(type="QUESTION_OPENED").count(), 1)

    def test_preview_group_question_service_returns_full_group(self):
        """「預覽題組」的伺服器部分：題目包含共同題幹與兩個小題。"""
        make_question_set(self.teacher, [single("一"), single("二"), group("題幹", "甲", "乙")])
        services.end_activity(self.teacher)
        activity = self.start()
        question = activity.questions.get(position=3)
        self.assertEqual(question.stem_text, "題幹")
        self.assertEqual([p.part_label for p in question.parts.all()], ["（1）", "（2）"])

    def test_unknown_question(self):
        with self.assertRaises(UserErrorException) as ctx:
            services.open_question(self.teacher, 999999, "60")
        self.assertEqual(ctx.exception.status, 404)


class TimeUpTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.activity = self.start()

    def test_countdown_reaches_zero(self):
        """「倒數歸零」：到期結算以「時間到」結束，結束時間為結束時間點。"""
        result = self.open(1, 10)
        self.clock.advance(10)
        self.assertTrue(services.close_if_due())
        rnd = QuestionRound.objects.get(pk=result.round.pk)
        self.assertEqual((rnd.closed_reason, rnd.closed_at), ("TIME_UP", result.round.ends_at))
        self.assertEqual(services.open_activity().phase, "CLOSED")
        self.assertFalse(services.close_if_due())  # 重複呼叫安全

    def test_not_due_before_end(self):
        self.open(1, 10)
        self.clock.advance(9.999)
        self.assertFalse(services.close_if_due())
        self.assertEqual(services.open_activity().phase, "ANSWERING")

    def test_nobody_online(self):
        """「到時沒有任何人在線」：2 分鐘後老師開啟畫面才結算，結束時間仍是開放後第 30 秒，送出保留。"""
        result = self.open(1, 30)
        self.clock.advance(5)
        self.submit(2, 1, "第二組")
        self.clock.advance(115)
        services.close_if_due()
        rnd = QuestionRound.objects.get(pk=result.round.pk)
        self.assertEqual(rnd.closed_reason, "TIME_UP")
        self.assertEqual((rnd.closed_at - rnd.opened_at).total_seconds(), 30)
        self.assertEqual(rnd.submissions.count(), 1)
        event = ActivityEvent.objects.get(type="QUESTION_CLOSED")
        self.assertEqual(event.at, rnd.ends_at)
        self.assertIsNone(event.actor)


class CloseAndEndTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.activity = self.start()

    def test_confirm_close(self):
        """「確認結束」：立即結束，原因為手動結束。"""
        self.open(2)
        self.clock.advance(12)
        self.assertTrue(self.close(2))
        rnd = self.q(2).rounds.get()
        self.assertEqual((rnd.closed_reason, rnd.closed_at), ("MANUAL", self.clock.current))
        self.assertEqual(services.open_activity().phase, "CLOSED")

    def test_manual_close_and_time_up_together(self):
        """「手動結束與時間到同時發生」：只結束一次，老師不會收到錯誤。"""
        self.open(1, 10)
        self.clock.advance(10)
        self.assertFalse(self.close(1))  # 時間到先處理，手動結束視為已達目標
        rnd = self.q(1).rounds.get()
        self.assertEqual(rnd.closed_reason, "TIME_UP")
        self.assertEqual(ActivityEvent.objects.filter(type="QUESTION_CLOSED").count(), 1)

    def test_two_devices_close(self):
        """「兩個裝置同時結束搶答」：只結束一次、只有一筆結果。"""
        self.open(1)
        self.assertTrue(self.close(1))
        self.clock.advance(1)
        self.assertFalse(self.close(1))
        self.assertEqual(QuestionRound.objects.filter(closed_at__isnull=False).count(), 1)
        self.assertEqual(ActivityEvent.objects.filter(type="QUESTION_CLOSED").count(), 1)

    def test_close_after_other_device_ended_activity(self):
        """另一個裝置先結束活動：本題已因此結束，結束搶答視為成功、沒有錯誤（「每題只結束一次」）。"""
        self.open(1)
        question = self.q(1)
        services.end_activity(self.teacher)
        self.assertFalse(services.close_question(self.teacher, question.pk))
        self.assertEqual(question.rounds.get().closed_reason, "ACTIVITY_ENDED")
        with self.assertRaises(UserErrorException):  # 未開放過的題目仍說明活動已結束
            services.close_question(self.teacher, self.q(2, services.latest_activity()).pk)

    def test_close_question_not_answering(self):
        self.open(1)
        with self.assertRaises(UserErrorException) as ctx:
            self.close(2)
        self.assertEqual(ctx.exception.error.message, "第 2 題沒有在作答中，無法結束搶答")
        self.assertIn("第 1 題作答中", ctx.exception.error.hint)
        self.assertEqual(services.open_activity().phase, "ANSWERING")

    def test_back_to_waiting(self):
        """「回到等待畫面」。"""
        self.open(1)
        self.close(1)
        self.assertTrue(services.back_to_waiting(self.teacher))
        activity = services.open_activity()
        self.assertEqual(activity.phase, "WAITING")
        self.assertIsNone(activity.current_question)
        self.assertFalse(services.back_to_waiting(self.teacher))  # 已在等待開放：視為成功
        self.assertEqual(ActivityEvent.objects.filter(type="BACK_TO_WAITING").count(), 1)

    def test_back_to_waiting_while_answering_rejected(self):
        self.open(1)
        with self.assertRaises(UserErrorException) as ctx:
            services.back_to_waiting(self.teacher)
        self.assertEqual(ctx.exception.error.message, "目前第 1 題作答中，無法回到等待畫面")
        self.assertEqual(services.open_activity().phase, "ANSWERING")

    def test_end_with_not_opened_questions(self):
        """「還有未開放的題目」：結束後活動結束。"""
        for position in (1, 2):
            self.open(position)
            self.close(position)
        self.assertTrue(services.end_activity(self.teacher))
        activity = Activity.objects.get()
        self.assertEqual((activity.phase, activity.is_open, activity.ended_at), ("ENDED", None, T0))
        self.assertIsNone(services.open_activity())

    def test_end_while_answering(self):
        """「作答中結束活動」：先以「結束活動」結束本題並保留送出。"""
        self.open(1)
        self.close(1)
        self.open(2)
        self.submit(1, 2, "第一組的答案")
        self.clock.advance(3)
        services.end_activity(self.teacher)
        rnd = self.q(2).rounds.get()
        self.assertEqual(rnd.closed_reason, "ACTIVITY_ENDED")
        self.assertEqual(rnd.closed_at, self.clock.current)
        self.assertEqual(rnd.submissions.get().parts.get().answer, "第一組的答案")
        result = services.question_result(self.q(2))
        self.assertEqual(result.winner.group_number, 1)
        self.assertEqual(Activity.objects.get().phase, "ENDED")
        types = list(ActivityEvent.objects.values_list("type", flat=True))
        self.assertEqual(types[-2:], ["QUESTION_CLOSED", "ENDED"])

    def test_operations_after_end(self):
        """「活動結束後再操作」：開放、回到等待被拒，結束活動視為成功。"""
        services.end_activity(self.teacher)
        for operation in (lambda: self.open(1), lambda: services.back_to_waiting(self.teacher),
                          lambda: services.close_question(self.teacher, 1)):
            with self.subTest(), self.assertRaises(UserErrorException) as ctx:
                operation()
            self.assertEqual(ctx.exception.error.message, "活動已結束")
        self.assertFalse(services.end_activity(self.teacher))
        self.assertEqual(ActivityEvent.objects.filter(type="ENDED").count(), 1)

    def test_end_without_any_activity(self):
        Activity.objects.all().delete()
        with self.assertRaises(UserErrorException) as ctx:
            services.end_activity(self.teacher)
        self.assertEqual(ctx.exception.error.message, "目前沒有進行中的活動")

    def test_start_new_activity_keeps_previous(self):
        """「開始新活動」：上一場的送出與結果仍保存。"""
        self.open(1)
        self.submit(3, 1, "上一場")
        self.close(1)
        services.end_activity(self.teacher)
        new = self.start()
        self.assertEqual(services.latest_activity(), new)
        self.assertEqual(Activity.objects.count(), 2)
        old = Activity.objects.exclude(pk=new.pk).get()
        self.assertEqual(services.question_result(old.questions.get(position=1)).winner.group_number, 3)


class NextQuestionTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.activity = self.start()

    def test_next_after_current(self):
        """「直接開放下一題」的預選：目前題目之後第一個未開放的題目。"""
        self.open(1)
        self.close(1)
        self.assertEqual(services.next_question(services.open_activity()).position, 2)

    def test_wraps_to_beginning(self):
        self.open(5)
        self.close(5)
        self.open(6)
        self.close(6)
        self.assertEqual(services.next_question(services.open_activity()).position, 1)

    def test_after_back_to_waiting_uses_last_opened(self):
        self.open(3)
        self.close(3)
        services.back_to_waiting(self.teacher)
        self.assertEqual(services.next_question(services.open_activity()).position, 4)

    def test_waiting_without_any_opened(self):
        self.assertEqual(services.next_question(self.activity).position, 1)

    def test_all_done(self):
        """「全部完成」：沒有預選。"""
        for position in range(1, 7):
            self.open(position)
            self.close(position)
        self.assertIsNone(services.next_question(services.open_activity()))


class ResultAndEventTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.activity = self.start()

    def test_result_with_submissions(self):
        """「有組別送出」：成功組別為第 2 組，順位 1、2、3。"""
        self.open(1)
        self.clock.advance(3.2)
        self.submit(2, 1, "第二組")
        self.clock.advance(1)
        self.submit(1, 1, "第一組")
        self.clock.advance(1)
        self.submit(3, 1, "第三組")
        self.close(1)
        result = services.question_result(self.q(1))
        self.assertEqual(result.winner.group_number, 2)
        self.assertEqual(result.winner.parts.get().answer, "第二組")
        self.assertEqual((result.winner.received_at - result.round.opened_at).total_seconds(), 3.2)
        self.assertEqual([(s.group_number, s.rank) for s in result.submissions], [(2, 1), (1, 2), (3, 3)])
        self.assertEqual(result.closed_reason, "MANUAL")
        self.assertEqual(result.closed_at, self.clock.current)

    def test_result_without_submissions(self):
        """「無人送出」：成功組別、答案、送出時間皆為空，結束原因照常記錄。"""
        self.open(1, 10)
        self.clock.advance(10)
        services.close_if_due()
        result = services.question_result(self.q(1))
        self.assertIsNone(result.winner)
        self.assertEqual(result.closed_reason, "TIME_UP")

    def test_only_valid_rounds_are_read(self):
        """「只讀取有效輪次」：作廢的輪次不出現在結果中。"""
        self.open(1)
        self.submit(1, 1, "答案")
        self.close(1)
        QuestionRound.objects.update(voided=True)
        self.assertIsNone(services.question_result(self.q(1)))
        self.assertEqual(services.winners_by_question(self.activity), {})

    def test_events_of_one_question(self):
        """「一題的事件」：開始、開放（60 秒）、結束（時間到、沒有操作者），不含答案。"""
        self.open(1, 60)
        self.submit(1, 1, "秘密答案內容")
        self.clock.advance(60)
        services.close_if_due()
        events = list(ActivityEvent.objects.order_by("id"))
        self.assertEqual(
            [(e.type, e.actor_id, e.question.position if e.question else None, e.detail) for e in events],
            [
                ("STARTED", self.teacher.pk, None, ""),
                ("QUESTION_OPENED", self.teacher.pk, 1, "60"),
                ("QUESTION_CLOSED", None, 1, "TIME_UP"),
            ],
        )
        dumped = str(list(ActivityEvent.objects.values()))
        self.assertNotIn("秘密答案內容", dumped)
