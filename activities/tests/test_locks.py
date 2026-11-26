"""鎖定（tasks 4.6、4.7；group-management「題目作答中不可變更組別」、activity-control「活動進行中鎖定題目集」）。"""

from unittest import mock

from django.test import Client
from django.urls import reverse

from accounts.models import User
from activities import services
from core.testing import create_student, get_group_count, set_group_count
from questions.models import QuestionSet
from questions.tests.helpers import QuestionTestCase, single_sample_doc

from .helpers import ActivityTestCase, FakeClock, make_groups

GROUP_LOCK = "搶答作答中，請於本題結束後再調整組別"
SET_LOCK = ("搶答活動進行中，無法變更題目集", "請先結束活動")


class GroupLockTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.start()
        self.teacher_c = self.teacher_client()

    def assign(self, account, group):
        return self.teacher_c.post(reverse("group_assign"), {"account": account, "group": str(group)})

    def test_assign_while_answering(self):
        """「作答中指派組別」：拒絕，學生仍在原組。"""
        self.open(1)
        student = self.student(2)
        response = self.assign(student.account, 3)
        self.assertContains(response, GROUP_LOCK, status_code=409)
        student.refresh_from_db()
        self.assertEqual(student.group_number, 2)

    def test_unassign_while_answering(self):
        self.open(1)
        student = self.student(2)
        response = self.teacher_c.post(reverse("group_assign"), {"account": student.account, "group": ""})
        self.assertContains(response, GROUP_LOCK, status_code=409)
        student.refresh_from_db()
        self.assertEqual(student.group_number, 2)

    def test_group_count_while_answering(self):
        self.open(1)
        response = self.teacher_c.post(reverse("group_count"), {"group_count": "6"})
        self.assertContains(response, GROUP_LOCK, status_code=409)
        self.assertEqual(get_group_count(), 4)

    def test_student_self_select_while_answering(self):
        """「作答中學生自選組別」：拒絕，學生仍未分配。"""
        newcomer = create_student("B1999", "新同學")
        self.open(1)
        client = Client()
        client.force_login(newcomer)
        response = client.post(reverse("student_group_select"), {"group": "1"})
        self.assertContains(response, GROUP_LOCK, status_code=409)
        newcomer.refresh_from_db()
        self.assertIsNone(newcomer.group_number)

    def test_allowed_after_question_closed(self):
        """「題目結束後可調整」：第 2 題的參與組別依調整後的成員計算，第 1 題結果不變。"""
        self.open(1)
        self.submit(2, 1, "第二組")
        self.close(1)
        student = self.student(2)
        response = self.assign(student.account, 3)
        self.assertEqual(response.status_code, 302)
        student.refresh_from_db()
        self.assertEqual(student.group_number, 3)
        result = self.open(2)
        self.assertEqual(
            list(result.round.participants.values_list("group_number", "member_count")),
            [(1, 1), (3, 2), (4, 1)],
        )
        self.assertEqual(services.question_result(self.q(1)).winner.group_number, 2)

    def test_allowed_in_other_phases(self):
        # 等待開放
        self.assertEqual(self.assign(self.student(1).account, 2).status_code, 302)
        # 活動結束
        services.end_activity(self.teacher)
        self.assertEqual(self.assign(self.student(1).account, 1).status_code, 302)

    def test_due_question_is_settled_before_checking(self):
        """已到期但尚未結算的題目不會誤擋組別調整（design D11 先到期結算）。"""
        self.open(1, 10)
        self.clock.advance(10)
        self.assertEqual(self.assign(self.student(1).account, 2).status_code, 302)
        self.assertEqual(services.open_activity().phase, "CLOSED")


class QuestionSetLockTests(QuestionTestCase):
    """活動進行中不可確認匯入、重新匯入或清除題目集；讀取學習單與編輯標註草稿不受限制。"""

    def setUp(self):
        super().setUp()
        self.clock = FakeClock()
        patcher = mock.patch("activities.clock.now", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.connect_google()
        self.book = self.add_single()
        self.assertEqual(self.import_doc(self.book, single_sample_doc()).status_code, 302)
        make_groups(1, 1)
        services.start_activity(self.teacher)
        self.before = list(QuestionSet.objects.values_list("draft_id", "question_count"))

    def assert_locked(self, response):
        # 題目管理的操作以「送出後轉回頁面」顯示錯誤（change 2 design D9）
        self.assertEqual(response.status_code, 302)
        page = self.client.get(response["Location"])
        self.assertContains(page, SET_LOCK[0])
        self.assertContains(page, SET_LOCK[1])
        self.assertEqual(list(QuestionSet.objects.values_list("draft_id", "question_count")), self.before)

    def test_clear_rejected_while_waiting(self):
        """「活動中清除題目集」。"""
        self.assert_locked(self.client.post(reverse("question_set_clear")))

    def test_confirm_and_reimport_rejected(self):
        # 讀取學習單與保存標註草稿不受限制
        self.assertEqual(self.read(self.book).status_code, 302)
        self.assertTrue(self.draft())
        self.assertEqual(self.save(single_sample_doc()).status_code, 200)
        self.assert_locked(self.confirm())
        self.assert_locked(self.client.post(reverse("question_set_reimport")))

    def test_lock_checked_again_inside_transaction(self):
        """開頭檢查通過後才開始活動（呼叫 Google 期間）：交易內的第二次檢查仍會拒絕。"""
        services.end_activity(self.teacher)
        self.read(self.book)
        self.save(single_sample_doc())
        from questions import services as question_services

        original = question_services.SheetsService.replace_annotations

        def start_during_google_call(sheets, *args, **kwargs):
            result = original(sheets, *args, **kwargs)
            services.start_activity(self.teacher)
            return result

        with mock.patch.object(question_services.SheetsService, "replace_annotations", start_during_google_call):
            self.assert_locked(self.confirm())

    def test_allowed_after_activity_ended(self):
        """「活動結束後可變更」：重新匯入成功。"""
        services.end_activity(self.teacher)
        response = self.client.post(reverse("question_set_reimport"))
        self.assertIn(response.status_code, (200, 302))
        self.assertEqual(self.save(single_sample_doc()).status_code, 200)
        self.assertEqual(self.confirm().status_code, 302)
        self.assertNotEqual(list(QuestionSet.objects.values_list("draft_id", "question_count")), self.before)

    def test_clear_allowed_after_end(self):
        services.end_activity(self.teacher)
        self.client.post(reverse("question_set_clear"))
        self.assertFalse(QuestionSet.objects.exists())


class NoActivityNoLockTests(ActivityTestCase):
    def test_no_lock_without_activity(self):
        from questions.locks import question_set_lock_error

        self.assertIsNone(question_set_lock_error())
        services.assert_group_change_allowed()
        self.start()
        error = question_set_lock_error()
        self.assertEqual((error.message, error.hint), SET_LOCK)
        services.assert_group_change_allowed()  # 等待開放不鎖組別
        set_group_count(4)
        self.assertEqual(User.objects.students().count(), 4)
