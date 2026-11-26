"""老師搶答活動頁（tasks 7.1～7.3；activity-control、activity-monitor、teacher-navigation spec）。"""

from django.test import Client
from django.urls import reverse

from accounts.models import User
from activities import services
from activities.models import Activity
from questions.models import QuestionSet

from .helpers import ActivityTestCase, group, single


class StartPanelTests(ActivityTestCase):
    group_sizes = (1, 1, 1)

    def page(self):
        return self.teacher_client().get(reverse("teacher_activity"))

    def test_ready(self):
        """「條件齊全」：題目集來源、6 題、參與組別 3 組與各組人數，按鈕可以按。"""
        response = self.page()
        self.assertContains(response, '<h2 class="page-title">搶答活動</h2>', html=True)
        self.assertContains(response, "題目集：期中複習／學習單・共 6 題")
        self.assertContains(response, "參與組別：3 組")
        for n in (1, 2, 3):
            self.assertContains(response, f"第 {n} 組：1 人")
        html = response.content.decode()
        button = html.split('action="/teacher/activity/start/"', 1)[1].split("</button>", 1)[0]
        self.assertIn("開始活動", button)
        self.assertNotIn("disabled", button.split("data-requires-connection", 1)[1])

    def test_missing_requirements(self):
        """「缺少條件」：按鈕停用，兩個原因與連結同時顯示。"""
        QuestionSet.objects.all().delete()
        User.objects.students().update(group_number=None)
        response = self.page()
        for text in ("尚未匯入題目", "前往題目管理", "尚無任何組別有學生", "前往組別管理"):
            self.assertContains(response, text)
        html = response.content.decode()
        button = html.split('action="/teacher/activity/start/"', 1)[1].split("</button>", 1)[0]
        self.assertIn("disabled", button)

    def test_links(self):
        """「開始活動面板的連結」：分別指向題目管理與學生管理（/teacher/students/）。"""
        QuestionSet.objects.all().delete()
        User.objects.students().update(group_number=None)
        html = self.page().content.decode()
        region = html.split("data-live-region", 1)[1]
        self.assertIn(f'href="{reverse("teacher_questions")}">前往題目管理</a>', region)
        self.assertIn(f'href="{reverse("student_manage")}">前往組別管理</a>', region)
        self.assertEqual(reverse("student_manage"), "/teacher/students/")
        client = self.teacher_client()
        self.assertContains(client.get(reverse("teacher_questions")), '<h2 class="page-title">題目管理</h2>', html=True)
        self.assertContains(client.get(reverse("student_manage")), '<h2 class="page-title">學生管理</h2>', html=True)


class TeacherBoardTests(ActivityTestCase):
    questions = [single("第一題題目"), single("第二題"), group("題組題幹", "小題甲", "小題乙"),
                 single("四"), single("五"), single("六")]

    def setUp(self):
        super().setUp()
        self.start()
        self.client = self.teacher_client()

    def page(self, **params):
        return self.client.get(reverse("teacher_activity"), params).content.decode()

    def test_waiting_shows_open_form_for_first_question(self):
        html = self.page()
        self.assertIn("等待開放", html)
        self.assertIn("已完成 0／6 題", html)
        self.assertIn('id="open-form-title">第 1 題</h3>', html)
        self.assertIn('name="seconds" value="60"', html)
        self.assertIn("開始搶答", html)
        self.assertIn("結束活動", html)

    def test_preview_group_question(self):
        """「預覽題組」：第 3 題（題組）、共同題幹、（1）（2）、秒數欄位與開始搶答。"""
        html = self.page(q=self.q(3).pk)
        self.assertIn("第 3 題（題組）", html)
        for text in ("題組題幹", "（1）", "小題甲", "（2）", "小題乙", "作答秒數", "開始搶答"):
            self.assertIn(text, html)

    def test_just_opened(self):
        """「剛開放」：剩餘時間、已送出 0／4 組，4 組皆未送出；作答中的提醒。"""
        self.open(1, 60)
        html = self.page()
        self.assertIn("作答中畫面含各組答案，請勿投影給學生", html)
        self.assertIn("剩餘時間", html)
        self.assertIn(">01:00<", html)
        self.assertIn("已送出 0／4 組", html)
        self.assertEqual(html.count("未送出"), 4)
        self.assertIn("結束搶答", html)
        self.assertIn('data-op-confirm="確定要結束第 1 題的搶答嗎？結束後各組無法再送出。"', html)
        self.assertNotIn("開始搶答", html)

    def test_groups_submit_in_order(self):
        """「組別陸續送出」：依順位列出，第 1 名標示目前最快、開放後 3.2 秒、送出者與答案。"""
        self.open(1)
        self.clock.advance(3.2)
        self.submit(2, 1, "第二組的答案")
        self.clock.advance(1)
        self.submit(1, 1, "第一組的答案")
        self.clock.advance(1)
        self.submit(3, 1, "第三組的答案")
        html = self.page()
        self.assertIn("已送出 3／4 組", html)
        first = html.index("第 1 名")
        self.assertLess(first, html.index("第 2 名"))
        self.assertLess(html.index("第 2 名"), html.index("第 3 名"))
        block = html[first:html.index("第 2 名")]
        for text in ("第 2 組", "目前最快", "開放後 3.2 秒", "送出者：學生2", "第二組的答案"):
            self.assertIn(text, block)
        self.assertIn("開放後 4.2 秒", html)
        self.assertEqual(html.count("未送出"), 1)
        self.assertNotIn("所有組別都已送出", html)

    def test_group_answers_listed_by_part(self):
        """「題組答案」：依（1）（2）分列。"""
        self.open(3)
        self.submit(1, 3, "甲的答案", "乙的答案")
        html = self.page()
        block = html.split("第 1 名", 1)[1]
        self.assertLess(block.index("（1）"), block.index("甲的答案"))
        self.assertLess(block.index("甲的答案"), block.index("（2）"))
        self.assertLess(block.index("（2）"), block.index("乙的答案"))

    def test_all_submitted(self):
        """「全部送出但時間未到」：顯示提示但不自動結束。"""
        self.open(1)
        for n in (1, 2, 3, 4):
            self.submit(n, 1)
        html = self.page()
        self.assertIn("所有組別都已送出，可提前結束搶答", html)
        self.assertEqual(services.open_activity().phase, "ANSWERING")

    def test_result_after_three_submissions(self):
        """「三組送出後結束」：結果看板、搶答成功、未送出、結束原因：手動結束；預選下一題。"""
        self.open(1)
        for n in (2, 1, 3):
            self.clock.advance(1)
            self.submit(n, 1, f"第{n}組")
        self.close(1)
        html = self.page()
        self.assertIn("第 1 題結果", html)
        self.assertIn("結束原因：手動結束", html)
        board = html.split("第 1 題結果", 1)[1].split("</section>", 1)[0]
        self.assertLess(board.index("第 1 名"), board.index("第 2 名"))
        self.assertIn("搶答成功", board.split("第 2 名", 1)[0])
        self.assertIn("第 2 組", board.split("第 2 名", 1)[0])
        self.assertIn("送出者：", board)
        self.assertIn("未送出", board)
        self.assertNotIn("本題無組別送出答案", board)
        # 開放下一題：預選第 2 題，並可回到等待畫面
        self.assertIn('id="open-form-title">第 2 題</h3>', html)
        self.assertIn("回到等待畫面", html)

    def test_no_submissions(self):
        """「無人送出」：本題無組別送出答案，所有參與組別未送出，結束原因時間到。"""
        self.open(1, 10)
        self.clock.advance(10)
        html = self.page()
        self.assertIn("本題無組別送出答案", html)
        self.assertIn("結束原因：時間到", html)
        board = html.split("第 1 題結果", 1)[1].split("</section>", 1)[0]
        self.assertEqual(board.count("未送出"), 4)

    def test_question_list_in_progress(self):
        """「進行中的清單」：已完成 1／6 題、已結束・第 2 組搶答成功、作答中、其餘未開放。"""
        self.open(1)
        self.submit(2, 1)
        self.close(1)
        self.open(2)
        html = self.page()
        listing = html.split('id="question-list-title"', 1)[1]
        self.assertIn("已完成 1／6 題", html)
        self.assertIn("已結束・第 2 組搶答成功", listing)
        self.assertIn("作答中", listing)
        self.assertEqual(listing.count("未開放"), 4)
        self.assertIn("第 3 題（題組）", listing)

    def test_no_one_label_in_list(self):
        self.open(1, 5)
        self.clock.advance(5)
        self.assertIn("已結束・無人送出", self.page())

    def test_answer_with_html_is_escaped(self):
        """「答案含 HTML」：原樣顯示並保留換行，沒有執行任何程式。"""
        self.open(1)
        self.submit(1, 1, "<script>alert(1)</script>\n第二行")
        html = self.page()
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;\n第二行", html)
        self.assertNotIn("<script>alert(1)</script>", html)

    def test_long_answer_can_expand(self):
        self.open(1)
        self.submit(1, 1, "\n".join(f"第 {n} 行" for n in range(1, 9)))
        html = self.page()
        self.assertIn("展開完整答案", html)
        self.assertIn("收合答案", html)
        self.assertIn("第 8 行", html)  # 不截斷內容

    def test_all_done(self):
        """「全部完成」：不預選任何題目並顯示提示。"""
        for position in range(1, 7):
            self.open(position)
            self.close(position)
        html = self.page()
        self.assertIn("本場題目已全部完成，可結束活動", html)
        self.assertNotIn("開始搶答", html)

    def test_end_confirm_text(self):
        """結束活動的確認文字依作答中與未開放題數組成（「還有未開放的題目」）。"""
        self.open(1)
        self.close(1)
        self.open(2)
        self.close(2)
        html = self.page()
        self.assertIn('data-op-confirm="尚有 4 題未開放，結束後無法再開放本場題目。確定結束活動？"', html)
        self.open(3)
        html = self.page()
        self.assertIn(
            'data-op-confirm="目前題目作答中，結束活動會先結束本題並保留已送出的答案。'
            '尚有 3 題未開放，結束後無法再開放本場題目。確定結束活動？"',
            html,
        )

    def test_summary_and_new_activity(self):
        """「檢視摘要」「開始新活動」。"""
        self.open(1)
        self.submit(2, 1)
        self.close(1)
        self.open(2)
        self.close(2)
        services.end_activity(self.teacher)
        html = self.page()
        self.assertIn("活動已結束：共 6 題，已完成 2 題", html)
        summary = html.split("活動已結束：共 6 題", 1)[1].split("</section>", 1)[0]
        self.assertIn("第 2 組搶答成功", summary)
        self.assertIn("無人送出", summary)
        self.assertEqual(summary.count("未開放"), 4)
        self.assertEqual(summary.count("查看結果"), 2)
        self.assertIn("開始新活動", html)
        self.assertIn('data-op-confirm="確定要開始新活動嗎？上一場的結果會保留，但不再顯示於新活動。"', html)
        response = self.client.post(reverse("activity_start"))
        self.assertEqual(self.json(response), {"ok": True})
        html = self.page()
        self.assertIn("已完成 0／6 題", html)
        self.assertNotIn("第 2 組搶答成功", html)


class TeacherEndpointTests(ActivityTestCase):
    def setUp(self):
        super().setUp()
        self.client = self.teacher_client()

    def post(self, name, **data):
        response = self.client.post(reverse(name), data)
        return response.status_code, self.json(response)

    def test_full_flow_through_endpoints(self):
        self.assertEqual(self.post("activity_start"), (200, {"ok": True}))
        q1 = self.q(1)
        self.assertEqual(self.post("activity_open", question=q1.pk, seconds="30"), (200, {"ok": True}))
        self.assertEqual(self.post("activity_open", question=q1.pk, seconds="30"), (200, {"ok": True}))  # 連點
        self.assertEqual(self.post("activity_close", question=q1.pk), (200, {"ok": True}))
        self.assertEqual(self.post("activity_close", question=q1.pk), (200, {"ok": True}))  # 另一個裝置
        self.assertEqual(self.post("activity_back_to_waiting"), (200, {"ok": True}))
        self.assertEqual(self.post("activity_end"), (200, {"ok": True}))
        self.assertEqual(self.post("activity_end"), (200, {"ok": True}))

    def test_errors_are_json_with_reason_and_hint(self):
        status, body = self.post("activity_start")
        self.post("activity_open", question=self.q(1).pk)
        status, body = self.post("activity_open", question=self.q(2).pk, seconds="60")
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["message"], "目前第 1 題作答中，請先結束搶答再開放其他題目")
        self.assertTrue(body["error"]["hint"])
        self.post("activity_close", question=self.q(1).pk)
        status, body = self.post("activity_open", question=self.q(2).pk, seconds="60.5")
        self.assertEqual((status, body["field"]), (400, "seconds"))
        self.assertEqual(body["error"], {"message": "作答秒數須為 5～600 的整數", "hint": "例如 60"})

    def test_start_without_question_set(self):
        """「尚未匯入題目」（直接送出請求）。"""
        QuestionSet.objects.all().delete()
        status, body = self.post("activity_start")
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], {"message": "尚未匯入題目", "hint": "請先到題目管理匯入學習單"})
        self.assertFalse(Activity.objects.exists())

    def test_student_cannot_use_teacher_operations(self):
        """「學生直接送出老師操作」：每個端點都回 403，狀態不變。"""
        self.start()
        self.open(1)
        student = self.student_client(1)
        urls = [
            ("post", reverse("activity_start"), {}),
            ("post", reverse("activity_open"), {"question": self.q(2).pk, "seconds": "60"}),
            ("post", reverse("activity_reopen"), {"question": self.q(1).pk, "seconds": "60", "confirm": "1"}),
            ("post", reverse("activity_close"), {"question": self.q(1).pk}),
            ("post", reverse("activity_back_to_waiting"), {}),
            ("post", reverse("activity_end"), {}),
            ("get", reverse("activity_teacher_state"), {}),
            ("get", reverse("activity_question_result", args=[self.q(1).pk]), {}),
        ]
        for method, url, data in urls:
            with self.subTest(url=url):
                response = getattr(student, method)(url, data)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(self.json(response)["error"]["message"], "此功能僅限老師使用")
        page = student.get(reverse("teacher_activity"))
        self.assertContains(page, "此功能僅限老師使用", status_code=403)
        activity = services.open_activity()
        self.assertEqual((activity.phase, activity.current_question.position), ("ANSWERING", 1))
        self.assertEqual(Activity.objects.count(), 1)

    def test_anonymous(self):
        self.start()
        anonymous = Client()
        self.assertRedirects(anonymous.get(reverse("teacher_activity")), reverse("login"))
        for url in (reverse("activity_teacher_state"), reverse("activity_question_result", args=[self.q(1).pk])):
            response = anonymous.get(url)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(self.json(response)["login_url"], reverse("login"))
        response = Client(enforce_csrf_checks=False).post(reverse("activity_end"))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(services.open_activity().phase, "WAITING")

    def test_get_not_allowed_for_operations(self):
        for name in (
            "activity_start",
            "activity_open",
            "activity_reopen",
            "activity_close",
            "activity_back_to_waiting",
            "activity_end",
        ):
            self.assertEqual(self.client.get(reverse(name)).status_code, 405)

    def test_result_endpoint(self):
        """「作答中查看前一題」的伺服器部分：已結束題目可查看，未結束回 404，都不改變狀態。"""
        self.start()
        self.open(1)
        self.submit(2, 1, "答案")
        self.close(1)
        self.open(2)
        response = self.client.get(reverse("activity_question_result", args=[self.q(1).pk]))
        body = self.json(response)
        self.assertEqual(body["title"], "第 1 題結果")
        self.assertIn("結束原因：手動結束", body["html"])
        self.assertIn("搶答成功", body["html"])
        response = self.client.get(reverse("activity_question_result", args=[self.q(2).pk]))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.json(response)["error"]["message"], "這一題還沒有結果")
        activity = services.open_activity()
        self.assertEqual((activity.phase, activity.current_question.position), ("ANSWERING", 2))

    def test_result_endpoint_only_for_latest_activity(self):
        self.start()
        self.open(1)
        self.close(1)
        old_question = self.q(1)
        services.end_activity(self.teacher)
        self.assertEqual(self.client.get(reverse("activity_question_result", args=[old_question.pk])).status_code, 200)
        self.start()
        self.assertEqual(self.client.get(reverse("activity_question_result", args=[old_question.pk])).status_code, 404)
