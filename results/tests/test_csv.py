"""匯出結果 CSV（result-export spec；tasks 4.1、4.2）。"""

from datetime import datetime
from datetime import timezone as dt_timezone
from unittest import mock
from urllib.parse import unquote

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from activities.models import Activity
from results import csv_export
from results.models import ExportEvent

from .helpers import ResultsTestCase, group, single

BOM = "﻿"


class EncodeTests(SimpleTestCase):
    """「CSV 檔案格式」「防範公式注入」。"""

    def test_field_rules(self):
        cases = [
            ("中文答案", "中文答案"),
            ("光合作用,需要光", '"光合作用,需要光"'),
            ('他說"你好"', '"他說""你好"""'),
            ("第一行\n第二行", '"第一行\n第二行"'),
            ("第一行\r\n第二行", '"第一行\r\n第二行"'),
            ("前面\r", '"前面\r"'),
            ("=1+1", "'=1+1"),
            ("@SUM(A1)", "'@SUM(A1)"),
            ('=HYPERLINK("http://example.com")', '"\'=HYPERLINK(""http://example.com"")"'),
            ("=a,b", "\"'=a,b\""),
            ("-5 度", "-5 度"),
            ("+3", "+3"),
            ("\t開頭", "\t開頭"),
            ("\r開頭", '"\r開頭"'),
            ("", ""),
            ("中間的 = 與 @ 不處理", "中間的 = 與 @ 不處理"),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(csv_export.encode_field(value), expected)

    def test_file_has_bom_and_crlf_after_every_row(self):
        data = csv_export.encode([["a", "b"], ["c", "d"]])
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(data.decode("utf-8"), BOM + "a,b\r\nc,d\r\n")

    def test_long_answer_kept_whole(self):
        answer = "長" * 499 + ","
        self.assertEqual(csv_export.encode_field(answer), '"' + answer + '"')


class CsvTestCase(ResultsTestCase):
    def download(self, client=None):
        return (client or self.teacher_client()).get(reverse("export_csv"))

    def text(self, response) -> str:
        body = response.content.decode("utf-8")
        self.assertTrue(body.startswith(BOM))
        return body[1:]

    def lines(self, response) -> list[str]:
        body = self.text(response)
        self.assertTrue(body.endswith("\r\n"))
        return body[:-2].split("\r\n")


class ExampleFileTests(CsvTestCase):
    """scenario「範例檔案內容」（SpecKit contracts/csv-format.md 的範例）。"""

    group_sizes = (1, 1, 1)
    questions = [single("單題"), group("題幹", "小題一", "小題二"), single("作答中"), single("未開放")]

    def test_example_matches_byte_for_byte(self):
        self.start()
        self.open(1)
        self.clock.advance(3.2)
        self.submit(2, 1, "光合作用,需要光")
        self.clock.advance(1.8)
        self.submit(1, 1, "=1+1")
        self.close(1)
        self.open(2)
        self.clock.advance(12.4)
        self.submit(1, 2, "第一行\n第二行", "-5 度")
        self.close(2)
        # 第 2 題的參與組別為第 1、2 組：讓第 3 組在開放前沒有成員不好做，改以資料表調整
        from activities.models import RoundParticipant

        RoundParticipant.objects.filter(round__question__position=2, group_number=3).delete()
        self.open(3)
        response = self.download()
        self.assertEqual(response.status_code, 200)
        expected = (
            BOM
            + "題號,小題,題目狀態,組別,搶答順位,是否搶答成功,送出時間（秒）,答案\r\n"
            + '1,,已結束,第 2 組,1,是,3.2,"光合作用,需要光"\r\n'
            + "1,,已結束,第 1 組,2,否,5.0,'=1+1\r\n"
            + "1,,已結束,第 3 組,未送出,否,,\r\n"
            + '2,（1）,已結束,第 1 組,1,是,12.4,"第一行\n第二行"\r\n'
            + "2,（2）,已結束,第 1 組,1,是,12.4,-5 度\r\n"
            + "2,（1）,已結束,第 2 組,未送出,否,,\r\n"
            + "2,（2）,已結束,第 2 組,未送出,否,,\r\n"
            + "3,,作答中,,,,,\r\n"
            + "4,,未開放,,,,,\r\n"
        )
        self.assertEqual(response.content, expected.encode("utf-8"))


class CsvRowTests(CsvTestCase):
    questions = [single("一"), group("題幹", "甲", "乙"), single("三"), single("四"), single("五")]

    def test_headers_type_and_rank_order(self):
        """「單題依順位排列」。"""
        self.start()
        self.finish(1, 2, 1, 3)  # 第 4 組未送出
        response = self.download()
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        lines = self.lines(response)
        self.assertEqual(lines[0], "題號,小題,題目狀態,組別,搶答順位,是否搶答成功,送出時間（秒）,答案")
        q1 = [line.split(",")[:7] for line in lines[1:5]]
        self.assertEqual(
            [row[3:6] for row in q1],
            [["第 2 組", "1", "是"], ["第 1 組", "2", "否"], ["第 3 組", "3", "否"], ["第 4 組", "未送出", "否"]],
        )
        self.assertEqual(lines[4], "1,,已結束,第 4 組,未送出,否,,")
        self.assertTrue(all(row[2] == "已結束" for row in q1))

    def test_group_question_one_row_per_group_and_part(self):
        """「題組每組每小題一列」：同一組的順位與送出時間相同。"""
        self.start()
        self.finish(2, 1)
        lines = [line for line in self.lines(self.download())[1:] if line.startswith("2,")]
        self.assertEqual(len(lines), 8)  # 4 組 × 2 小題
        self.assertEqual(lines[0].split(",")[:7], ["2", "（1）", "已結束", "第 1 組", "1", "是", "1.0"])
        self.assertEqual(lines[1].split(",")[:7], ["2", "（2）", "已結束", "第 1 組", "1", "是", "1.0"])
        self.assertEqual(lines[2], "2,（1）,已結束,第 2 組,未送出,否,,")
        self.assertEqual(lines[3], "2,（2）,已結束,第 2 組,未送出,否,,")

    def test_answering_not_opened_and_no_submission(self):
        """「作答中、未開放與無人送出」，以及 SC-007 的列數公式。"""
        self.start()
        self.finish(1, 1)
        self.finish(5)  # 已結束、4 組都沒有送出
        self.open(3)
        self.submit(1, 3, "作答中的答案")
        lines = self.lines(self.download())[1:]
        self.assertIn("3,,作答中,,,,,", lines)
        self.assertIn("4,,未開放,,,,,", lines)
        self.assertIn("2,,未開放,,,,,", lines)  # 未開放的題組也只有一列
        self.assertNotIn("作答中的答案", "".join(lines))
        q5 = [line for line in lines if line.startswith("5,")]
        self.assertEqual([line.split(",")[4] for line in q5], ["未送出"] * 4)
        # 列數＝已結束題目的參與組數 × 小題數，加上作答中與未開放題數
        self.assertEqual(len(lines), 4 * 1 + 4 * 1 + 3)

    def test_voided_rounds_never_appear(self):
        """「作廢輪次不出現」「重新作答中的題目」。"""
        self.start()
        self.finish(1, 1, answers={1: ["舊答案"]})
        self.simulate_reopen(1)
        self.submit(3, 1, "新答案")
        lines = self.lines(self.download())[1:]
        self.assertEqual([line for line in lines if line.startswith("1,")], ["1,,作答中,,,,,"])
        self.assertNotIn("舊答案", "".join(lines))
        self.assertNotIn("新答案", "".join(lines))
        self.close(1)
        lines = self.lines(self.download())[1:]
        q1 = [line for line in lines if line.startswith("1,")]
        self.assertEqual(q1[0].split(",")[3:6], ["第 3 組", "1", "是"])
        self.assertNotIn("舊答案", "".join(lines))

    def test_no_student_data(self):
        """「沒有送出者資料」。"""
        self.start()
        self.finish(1, 1, 2, 3, 4)
        body = self.text(self.download())
        for members in self.members.values():
            for student in members:
                self.assertNotIn(student.display_name, body)
                self.assertNotIn(student.account, body)

    def test_filename_uses_taiwan_time(self):
        """「檔名」：活動開始時間的台灣時間（UTC+8）。"""
        self.clock.current = datetime(2026, 11, 24, 1, 30, tzinfo=dt_timezone.utc)
        self.start()
        response = self.download()
        disposition = response["Content-Disposition"]
        self.assertIn('filename="activity-results.csv"', disposition)
        self.assertEqual(unquote(disposition.split("filename*=UTF-8''", 1)[1]), "搶答結果_20261124-0930.csv")

    def test_export_event(self):
        """「匯出留下紀錄」：列數不含標題列，紀錄不含答案。"""
        activity = self.start()
        self.finish(1, 1, 2, answers={1: ["機密答案一"], 2: ["機密答案二"]})
        self.download()
        event = ExportEvent.objects.get()
        self.assertEqual(
            (event.type, event.actor, event.activity, event.rows, event.spreadsheet_id),
            (ExportEvent.Type.CSV_EXPORTED, self.teacher, activity, 4 + 4, None),
        )
        self.assertNotIn("機密答案", repr(ExportEvent.objects.values().get()))

    def test_latest_activity_only(self):
        self.start()
        self.finish(1, 1, answers={1: ["上一場的答案"]})
        from activities import services

        services.end_activity(self.teacher)
        self.clock.advance(60)
        latest = self.start()
        self.assertEqual(ExportEvent.objects.count(), 0)
        body = self.text(self.download())
        self.assertNotIn("上一場的答案", body)
        self.assertEqual(ExportEvent.objects.get().activity, latest)


class CsvAccessTests(CsvTestCase):
    def test_no_activity(self):
        """「直接送出匯出請求但沒有任何活動」。"""
        response = self.download()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self.json(response)["error"],
            {"message": "尚無搶答活動結果可寫回或匯出", "hint": "請先開始活動並完成至少一題"},
        )
        self.assertFalse(Activity.objects.exists())

    def test_works_without_google(self):
        """「沒有 Google 帳號也能匯出」：未連結（預設）與未設定 Google 串接。"""
        self.start()
        self.finish(1, 1)
        self.assertEqual(self.download().status_code, 200)
        with override_settings(GOOGLE_CONFIGURED=False):
            self.assertEqual(self.download().status_code, 200)

    def test_student_is_rejected(self):
        """「學生直接呼叫匯出」。"""
        self.start()
        self.finish(1, 1, answers={1: ["不能外洩的答案"]})
        response = self.download(self.student_client(1))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.json(response)["error"]["message"], "此功能僅限老師使用")
        body = response.content.decode("utf-8")
        self.assertNotIn("不能外洩的答案", body)
        self.assertNotIn("第 1 組", body)
        self.assertFalse(ExportEvent.objects.exists())

    def test_not_logged_in(self):
        from django.test import Client

        response = Client().get(reverse("export_csv"))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.json(response)["login_url"], reverse("login"))

    def test_post_not_allowed(self):
        with mock.patch("results.views.csv_export.encode") as encode:
            self.assertEqual(self.teacher_client().post(reverse("export_csv")).status_code, 405)
        encode.assert_not_called()
