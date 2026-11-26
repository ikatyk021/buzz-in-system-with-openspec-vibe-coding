"""伺服器重新啟動後的恢復（activity-extras tasks 4.1～4.3；activity-control「伺服器在作答中重新啟動」
「重新啟動取消作答的老師提示」、student-buzzer「伺服器重新啟動後的學生畫面」；design D4、D5）。"""

from io import StringIO
from unittest import mock

from django.contrib.staticfiles.management.commands.runserver import Command as StaticfilesRunserverCommand
from django.core.management import call_command, get_commands
from django.db import OperationalError

from activities import recovery, services
from activities.management.commands.runserver import Command as RunserverCommand
from activities.models import ActivityEvent, QuestionRound, RoundParticipant, Submission, SubmissionPart
from activities.views_model import student_view, teacher_view

from .helpers import ActivityTestCase

CANCELLED_NOTICE = "伺服器重新啟動，第 2 題作答已取消，可重新開放"
RESTORED_NOTICE = "伺服器重新啟動，第 1 題重新作答已取消，保留原結果"


class RecoveryTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.activity = self.start()

    def answering_second_question(self):
        """第 1 題已結束（第 2 組成功），第 2 題作答中且第 1、3 組已送出。"""
        self.open(1)
        self.submit(2, 1, "第一題")
        self.close(1)
        self.open(2)
        self.submit(1, 2, "第二題第 1 組")
        self.submit(3, 2, "第二題第 3 組")

    def test_restart_while_answering(self):
        """「作答中重新啟動」：送出 0 筆殘留、第 1 題結果不變，再次開放後各組都可送出。"""
        self.answering_second_question()
        result = recovery.recover_after_restart()
        self.assertEqual((result.question.position, result.kind), (2, recovery.CANCELLED))
        activity = services.open_activity()
        self.assertEqual((activity.phase, activity.current_question_id), ("WAITING", None))
        question = self.q(2)
        self.assertEqual((question.status, question.current_round), ("NOT_OPENED", 0))
        self.assertFalse(QuestionRound.objects.filter(question=question).exists())
        self.assertFalse(Submission.objects.filter(round__question=question).exists())
        self.assertEqual(SubmissionPart.objects.filter(answer__startswith="第二題").count(), 0)
        self.assertEqual(RoundParticipant.objects.filter(round__question=question).count(), 0)
        self.assertEqual(services.question_result(self.q(1)).winner.group_number, 2)
        # 再次開放：輪次編號重新使用，第 1 組可以再送出
        reopened = self.open(2)
        self.assertEqual(reopened.round.number, 1)
        self.assertEqual(self.submit(1, 2, "重新作答").rank, 1)

    def test_restart_while_reopened(self):
        """「重新開放的題目作答中重新啟動」：恢復原結果、舊輪未作廢、新一輪與其送出不存在。"""
        self.open(1)
        self.submit(2, 1, "第一輪")
        self.close(1)
        services.reopen_question(self.teacher, self.q(1).pk, "60", True)
        self.submit(3, 1, "第二輪")
        result = recovery.recover_after_restart()
        self.assertEqual(result.kind, recovery.RESTORED)
        question = self.q(1)
        self.assertEqual((question.status, question.current_round), ("CLOSED", 1))
        self.assertEqual(list(QuestionRound.objects.values_list("number", "voided")), [(1, False)])
        self.assertFalse(Submission.objects.filter(group_number=3).exists())
        self.assertEqual(services.question_result(question).winner.group_number, 2)
        self.assertEqual(services.winners_by_question(self.activity), {question.pk: 2})
        self.assertEqual(services.open_activity().phase, "WAITING")

    def test_expired_but_not_settled(self):
        """「已過結束時間但尚未結算」：不先到期結算，一律取消。"""
        self.open(1, 30)
        self.submit(1, 1, "結束前送出")
        self.clock.advance(150)
        result = recovery.recover_after_restart()
        self.assertEqual(result.kind, recovery.CANCELLED)
        self.assertEqual(self.q(1).status, "NOT_OPENED")
        self.assertFalse(Submission.objects.exists())
        self.assertEqual(services.open_activity().phase, "WAITING")

    def test_other_phases_unchanged(self):
        """「其他階段重新啟動」：等待開放、已結束、活動結束、沒有活動都不變。"""
        self.assertIsNone(recovery.recover_after_restart())  # 等待開放
        self.open(1)
        self.submit(1, 1, "答案")
        self.close(1)
        before = list(QuestionRound.objects.values())
        self.assertIsNone(recovery.recover_after_restart())  # 已結束
        self.assertEqual(services.open_activity().phase, "CLOSED")
        self.assertEqual(list(QuestionRound.objects.values()), before)
        self.assertEqual(student_view(self.student(1))["state"], "CLOSED")
        services.end_activity(self.teacher)
        self.assertIsNone(recovery.recover_after_restart())  # 活動結束
        self.assertEqual(ActivityEvent.objects.filter(type="RESTART_CANCELLED").count(), 0)

    def test_no_activity(self):
        services.end_activity(self.teacher)
        from activities.models import Activity

        Activity.objects.all().delete()
        self.assertIsNone(recovery.recover_after_restart())

    def test_events(self):
        """「重新開放與重新啟動的事件」：重新開放（30 秒、取代第 2 組）與重新啟動取消（沒有操作者），不含答案。"""
        self.open(1)
        self.submit(2, 1, "秘密答案內容")
        self.close(1)
        services.reopen_question(self.teacher, self.q(1).pk, "30", True)
        recovery.recover_after_restart()
        events = list(ActivityEvent.objects.order_by("id").values_list("type", "actor_id", "question__position", "detail"))
        self.assertEqual(
            events[-2:],
            [("QUESTION_REOPENED", self.teacher.pk, 1, "30;2"), ("RESTART_CANCELLED", None, 1, "RESTORED")],
        )
        self.assertNotIn("秘密答案內容", str(list(ActivityEvent.objects.values())))

    def test_student_view_after_restart(self):
        """student-buzzer「已送出後伺服器重新啟動」：等待開放、沒有本組已送出，之後可重新送出。"""
        self.open(1)
        self.submit(2, 1, "已送出的答案")
        client = self.student_client(2)
        before = self.student_state(client)
        self.assertIn("本組已送出", before["html"])
        recovery.recover_after_restart()
        after = self.student_state(client)
        self.assertNotEqual(after["version"], before["version"])
        self.assertIn("等待老師開放題目", after["html"])
        self.assertNotIn("本組已送出", after["html"])
        self.assertNotIn("伺服器重新啟動", after["html"])
        self.assertNotIn("已送出的答案", after["html"])
        self.open(1)
        self.assertEqual(self.submit(2, 1, "重新作答").round.number, 1)


class RestartNoticeTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.start()

    def test_notice_after_reconnect(self):
        """「重新連線後看到提示」：老師輪詢回應顯示等待開放與提示，版本改變。"""
        self.open(1)
        self.close(1)
        self.open(2)
        client = self.teacher_client()
        before = self.teacher_state(client)
        recovery.recover_after_restart()
        after = self.teacher_state(client)
        self.assertNotEqual(after["version"], before["version"])
        self.assertIn(CANCELLED_NOTICE, after["html"])
        self.assertIn("等待開放", after["html"])
        self.assertEqual(teacher_view()["notice"], CANCELLED_NOTICE)

    def test_notice_for_reopened_question(self):
        """「重新開放的題目被取消」。"""
        self.open(1)
        self.close(1)
        services.reopen_question(self.teacher, self.q(1).pk, "60", True)
        recovery.recover_after_restart()
        response = self.teacher_client().get("/teacher/")
        self.assertContains(response, RESTORED_NOTICE)

    def test_notice_disappears_after_next_operation(self):
        """「下一次操作後提示消失」：開放、重新開放、結束活動後都沒有提示。"""
        cases = {
            "open": lambda: self.open(2),
            "reopen": lambda: services.reopen_question(self.teacher, self.q(1).pk, "60", True),
            "end": lambda: services.end_activity(self.teacher),
        }
        for name, operation in cases.items():
            with self.subTest(operation=name):
                services.end_activity(self.teacher)
                self.start()
                self.open(1)
                self.close(1)
                self.open(2)
                recovery.recover_after_restart()
                self.assertEqual(teacher_view()["notice"], CANCELLED_NOTICE)
                operation()
                self.assertFalse(teacher_view().get("notice"))
                self.assertNotIn("伺服器重新啟動", self.teacher_state(self.teacher_client())["html"])

    def test_no_notice_normally(self):
        self.open(1)
        self.close(1)
        self.assertEqual(teacher_view()["notice"], "")


class RunserverCommandTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.start()
        self.open(1)
        # 指令在恢復後會關閉資料庫連線；測試中不能關掉 TestCase 的連線
        patcher = mock.patch("activities.management.commands.runserver.connection")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_runserver_comes_from_activities(self):
        self.assertEqual(get_commands()["runserver"], "activities")

    def test_inner_run_recovers_before_serving(self):
        """伺服器開始服務之前已完成恢復，並在主控台印出提示。"""
        phases = []

        def fake_inner_run(command, *args, **options):
            phases.append(services.open_activity().phase)

        out = StringIO()
        command = RunserverCommand(stdout=out)
        with mock.patch.object(StaticfilesRunserverCommand, "inner_run", fake_inner_run):
            command.inner_run(use_threading=True)
        self.assertEqual(phases, ["WAITING"])
        self.assertIn("伺服器重新啟動，第 1 題作答已取消，可重新開放", out.getvalue())

    def test_database_error_is_skipped(self):
        """資料表尚未建立時略過恢復，伺服器照常啟動。"""
        served = []
        with (
            mock.patch("activities.recovery.recover_after_restart", side_effect=OperationalError("no such table")),
            mock.patch.object(StaticfilesRunserverCommand, "inner_run", lambda *a, **k: served.append(True)),
        ):
            RunserverCommand(stdout=StringIO()).inner_run()
        self.assertEqual(served, [True])

    def test_other_commands_do_not_recover(self):
        """「其他管理指令不視為重新啟動」：check 與 migrate 不呼叫恢復，題目仍在作答中。"""
        with mock.patch("activities.recovery.recover_after_restart") as recover:
            call_command("check", stdout=StringIO())
            call_command("migrate", verbosity=0, stdout=StringIO())
        recover.assert_not_called()
        self.assertEqual(services.open_activity().phase, "ANSWERING")
        self.assertEqual(self.q(1).status, "ANSWERING")
