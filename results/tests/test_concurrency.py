"""確認寫回的並行（answer-writeback「重複確認只寫入一次」；task 5.5、design D4）。

TransactionTestCase：每個執行緒各自連線到檔案型的測試資料庫。寫入 Google 的呼叫被攔住，讓第二個確認一定在
第一個寫入途中抵達。
"""

import threading

from django.db import close_old_connections, connection
from django.test import TransactionTestCase

from activities import services
from activities.tests.helpers import make_groups, make_question_set
from core.testing import create_teacher
from google_sheets.testing import fake_google
from results import writeback
from results.errors import WritebackError
from results.models import ExportEvent

from .helpers import connect_google, make_sheet


class ConcurrentConfirmTests(TransactionTestCase):
    def setUp(self):
        manager = fake_google()
        self.google = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        writeback.reset()
        self.addCleanup(writeback.reset)
        self.teacher = create_teacher()
        question_set = make_question_set(self.teacher)
        self.members = make_groups(1, 1)
        self.book = make_sheet(self.google, question_set)
        connect_google(self.google, self.teacher)
        activity = services.start_activity(self.teacher)
        for position, group_number in ((1, 1), (2, 2)):
            question = activity.questions.get(position=position)
            services.open_question(self.teacher, question.pk, "60")
            services.submit_answer(self.members[group_number][0], question.pk, None, ["答案"])
            services.close_question(self.teacher, question.pk)

    def test_second_confirm_during_write_is_in_progress(self):
        """「連點確認寫回」：兩個裝置幾乎同時確認同一份預覽，只寫入一次。"""
        p = writeback.preview(self.teacher)
        entered, release = threading.Event(), threading.Event()
        original = self.google.update_values

        def slow_update(*args, **kwargs):
            entered.set()
            release.wait(10)
            return original(*args, **kwargs)

        self.google.update_values = slow_update
        results = {}

        def first():
            try:
                results["first"] = writeback.confirm(self.teacher, p.preview_id, "", [])
            except Exception as exc:  # noqa: BLE001
                results["first"] = exc
            finally:
                connection.close()

        thread = threading.Thread(target=first)
        thread.start()
        self.assertTrue(entered.wait(10))
        with self.assertRaises(WritebackError) as ctx:
            writeback.confirm(self.teacher, p.preview_id, "", [])
        self.assertEqual(ctx.exception.error.message, "寫回進行中，請稍候")
        release.set()
        thread.join(10)
        close_old_connections()

        outcome = results["first"]
        self.assertNotIsInstance(outcome, Exception)
        self.assertEqual(outcome.written_cells, 2)
        self.assertIs(writeback.confirm(self.teacher, p.preview_id, "", []), outcome)  # 完成後回傳同一份結果
        self.assertEqual(len(self.google.writes), 1)
        self.assertEqual(ExportEvent.objects.filter(type=ExportEvent.Type.WRITEBACK_SUCCEEDED).count(), 1)
