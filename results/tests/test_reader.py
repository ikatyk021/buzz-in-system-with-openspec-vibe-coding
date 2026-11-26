"""最近一場活動的有效結果（task 3.2、design D2）。"""

from activities import services

from results import reader

from .helpers import ResultsTestCase, group, single


class ReaderTests(ResultsTestCase):
    questions = [single("單題一"), group("題幹", "小題一", "小題二"), single("單題三"), single("單題四")]

    def test_closed_question_with_ranks_and_unsent_groups(self):
        activity = self.start()
        self.finish(1, 2, 1, 3, gap=1.04)  # 第 4 組未送出
        q1 = reader.outcomes(activity)[0]
        self.assertEqual(q1.status, reader.CLOSED)
        self.assertEqual(q1.round_number, 1)
        self.assertEqual(q1.participants, [1, 2, 3, 4])
        self.assertEqual([(s.group_number, s.rank) for s in q1.submissions], [(2, 1), (1, 2), (3, 3)])
        self.assertEqual([s.elapsed for s in q1.submissions], ["1.0", "2.1", "3.1"])
        self.assertEqual(q1.winner.group_number, 2)
        self.assertEqual(q1.winner.answers, {0: "第 2 組第 1 題答案1"})
        self.assertEqual(q1.title, "第 1 題")

    def test_group_question_parts(self):
        activity = self.start()
        self.finish(2, 1)
        q2 = reader.outcomes(activity)[1]
        self.assertTrue(q2.is_group)
        self.assertEqual([(p.part_index, p.part_label, p.answer_cell) for p in q2.parts],
                         [(0, "（1）", "G6"), (1, "（2）", "G7")])
        self.assertEqual(q2.winner.answers, {0: "第 1 組第 2 題答案1", 1: "第 1 組第 2 題答案2"})
        self.assertEqual(q2.part_title(q2.parts[1]), "第 2 題（2）")
        q1 = reader.outcomes(activity)[0]
        self.assertEqual(q1.part_title(q1.parts[0]), "第 1 題")

    def test_answering_and_not_opened_have_no_submissions(self):
        activity = self.start()
        self.open(3)
        self.submit(1, 3, "作答中的答案")
        out = {o.position: o for o in reader.outcomes(activity)}
        self.assertEqual(out[3].status, reader.ANSWERING)
        self.assertEqual((out[3].submissions, out[3].participants, out[3].round_number), ([], [], None))
        self.assertEqual(out[4].status, reader.NOT_OPENED)
        self.assertIsNone(out[4].winner)

    def test_voided_rounds_are_never_read(self):
        activity = self.start()
        self.finish(1, 1, answers={1: ["舊答案"]})
        self.reopen(1)
        self.submit(2, 1, "新答案")
        reopened = reader.outcomes(activity)[0]
        self.assertEqual(reopened.status, reader.ANSWERING)
        self.assertEqual(reopened.submissions, [])  # 作答中：重新開放前的舊輪次（此時尚未作廢）也不讀
        self.close(1)
        closed = reader.outcomes(activity)[0]
        self.assertEqual(closed.round_number, 2)
        self.assertEqual([(s.group_number, s.answers) for s in closed.submissions], [(2, {0: "新答案"})])

    def test_restart_restores_previous_result(self):
        """activity-extras：重新作答時伺服器重新啟動 → 恢復原結果，寫回與匯出讀回原本的輪次。"""
        from activities.recovery import RESTORED, recover_after_restart

        activity = self.start()
        self.finish(1, 1, answers={1: ["原本的答案"]})
        self.reopen(1)
        self.submit(2, 1, "被取消的答案")
        self.assertEqual(recover_after_restart().kind, RESTORED)
        restored = reader.outcomes(activity)[0]
        self.assertEqual((restored.status, restored.round_number), (reader.CLOSED, 1))
        self.assertEqual([(s.group_number, s.answers) for s in restored.submissions], [(1, {0: "原本的答案"})])

    def test_no_student_data(self):
        activity = self.start()
        self.finish(1, 1, 2)
        text = repr(reader.outcomes(activity))
        for members in self.members.values():
            for student in members:
                self.assertNotIn(student.display_name, text)
                self.assertNotIn(student.account, text)

    def test_query_count_does_not_grow_with_questions(self):
        activity = self.start()
        self.finish(1, 1, 2)
        self.finish(2, 3)
        with self.assertNumQueries(6):
            reader.outcomes(activity)
        self.finish(3, 4, 1)
        with self.assertNumQueries(6):
            reader.outcomes(activity)

    def test_latest_activity(self):
        self.assertIsNone(reader.latest_activity())
        first = self.start()
        services.end_activity(self.teacher)
        self.clock.advance(10)
        self.assertEqual(reader.latest_activity(), first)
        second = self.start()
        self.assertEqual(reader.latest_activity(), second)
