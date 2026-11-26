"""並行（tasks 5.2；student-buzzer「搶答順位由伺服器決定」、activity-control「每題只結束一次」；design D14）。

使用 TransactionTestCase 與檔案型的測試資料庫（settings_test），每個執行緒各自連線，
真正以 SQLite 的 IMMEDIATE 交易互相等待寫入鎖。
"""

import threading
from unittest import mock

from django.db import close_old_connections, connection
from django.test import TransactionTestCase

from activities import services
from activities.models import ActivityEvent, QuestionRound, Submission
from core.errors import UserErrorException
from core.testing import create_teacher

from .helpers import FakeClock, make_groups, make_question_set

GROUPS = 10


def run_together(functions):
    """讓所有函式在同一時間點開始執行，回傳各自的結果或例外。"""
    barrier = threading.Barrier(len(functions))
    results = [None] * len(functions)

    def worker(index, function):
        try:
            barrier.wait()
            results[index] = function()
        except Exception as exc:  # noqa: BLE001（測試要收集每個執行緒的結果）
            results[index] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i, f)) for i, f in enumerate(functions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    close_old_connections()
    return results


class ConcurrentSubmitTests(TransactionTestCase):
    def setUp(self):
        # 真實時間（不替換時鐘），received_at 才會反映伺服器接受的先後
        self.teacher = create_teacher()
        make_question_set(self.teacher)
        self.members = make_groups(*([1] * GROUPS))
        services.start_activity(self.teacher)
        activity = services.open_activity()
        self.question = activity.questions.get(position=1)
        services.open_question(self.teacher, self.question.pk, "60")

    def test_ten_groups_submit_at_once(self):
        """「十組同時送出」：順位 1–10 不重複、只有一筆順位 1、received_at 依順位遞增；連續 5 次。"""
        for attempt in range(5):
            with self.subTest(attempt=attempt):
                if attempt:
                    Submission.objects.all().delete()
                results = run_together(
                    [
                        (lambda s=self.members[n][0]: services.submit_answer(s, self.question.pk, None, [f"第 {s.group_number} 組"]))
                        for n in range(1, GROUPS + 1)
                    ]
                )
                errors = [r for r in results if isinstance(r, Exception)]
                self.assertEqual(errors, [])
                rows = list(Submission.objects.order_by("rank").values_list("rank", "group_number", "received_at"))
                self.assertEqual([r[0] for r in rows], list(range(1, GROUPS + 1)))
                self.assertEqual(sorted(r[1] for r in rows), list(range(1, GROUPS + 1)))
                received = [r[2] for r in rows]
                self.assertEqual(received, sorted(received))

    def test_same_group_two_tabs(self):
        """「兩個分頁同時送出」：同組只有一筆被接受。"""
        student = self.members[1][0]
        results = run_together(
            [lambda: services.submit_answer(student, self.question.pk, None, ["分頁"]) for _ in range(4)]
        )
        accepted = [r for r in results if isinstance(r, Submission)]
        rejected = [r for r in results if isinstance(r, UserErrorException)]
        self.assertEqual(len(accepted), 1)
        self.assertEqual(len(rejected), 3)
        for exc in rejected:
            self.assertEqual(exc.error.message, "本組已送出過此題答案，每組每題只能送出一次")
        self.assertEqual(Submission.objects.count(), 1)


class ConcurrentCloseTests(TransactionTestCase):
    def setUp(self):
        self.clock = FakeClock()
        patcher = mock.patch("activities.clock.now", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.teacher = create_teacher()
        make_question_set(self.teacher)
        make_groups(1, 1)
        services.start_activity(self.teacher)
        self.question = services.open_activity().questions.get(position=1)
        services.open_question(self.teacher, self.question.pk, "10")

    def test_time_up_and_manual_close_together(self):
        """時間到、兩個裝置的手動結束與結束活動同時發生：只結束一次、沒有錯誤。"""
        self.clock.advance(10)
        results = run_together(
            [
                services.close_if_due,
                lambda: services.close_question(self.teacher, self.question.pk),
                lambda: services.close_question(self.teacher, self.question.pk),
                lambda: services.end_activity(self.teacher),
            ]
        )
        self.assertEqual([r for r in results if isinstance(r, Exception)], [])
        self.assertEqual(QuestionRound.objects.filter(closed_at__isnull=False).count(), 1)
        self.assertEqual(ActivityEvent.objects.filter(type="QUESTION_CLOSED").count(), 1)
        self.assertEqual(ActivityEvent.objects.filter(type="ENDED").count(), 1)

    def test_two_tabs_start_activity(self):
        """「兩個分頁同時開始活動」：只建立一場。"""
        services.end_activity(self.teacher)
        results = run_together([lambda: services.start_activity(self.teacher) for _ in range(3)])
        started = [r for r in results if not isinstance(r, Exception)]
        rejected = [r for r in results if isinstance(r, UserErrorException)]
        self.assertEqual(len(started), 1)
        self.assertEqual(len(rejected), 2)
        self.assertEqual(rejected[0].error.message, "已有進行中的搶答活動")
