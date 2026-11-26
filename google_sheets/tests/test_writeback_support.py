"""寫回用的串接層附加功能（sheets-writeback-csv-export tasks 2.1～2.3）。

受保護範圍的讀取與轉換、標註格與題號查詢、FakeGoogle 的受保護範圍與寫入紀錄。不連網。
"""

from unittest import mock

from django.test import SimpleTestCase

from google_sheets import codec, http
from google_sheets.gateway import SheetsGateway, protected_areas
from google_sheets.grid import GridArea, GridSnapshot, ProtectedArea
from google_sheets.http import GoogleHttpError
from google_sheets.testing import FakeGoogle, area_of, single_sample

from .test_adapters import SID, Recorder
from .test_codec import DOC


class ProtectedAreaConversionTests(SimpleTestCase):
    """google-sheets-integration spec「寫入指定格子」：讀出受保護範圍。"""

    def test_grid_request_and_conversion(self):
        rec = Recorder(
            {
                "sheets": [
                    {
                        "protectedRanges": [
                            # G5:G6（0 起算、結尾不含）
                            {"range": {"startRowIndex": 4, "endRowIndex": 6, "startColumnIndex": 6, "endColumnIndex": 7},
                             "requestingUserCanEdit": False},
                            # 整張分頁，但 B 欄例外
                            {"range": {"sheetId": 0}, "unprotectedRanges": [{"startColumnIndex": 1, "endColumnIndex": 2}]},
                            # 只顯示警告：可寫入，不列入
                            {"range": {"startRowIndex": 0, "endRowIndex": 1}, "warningOnly": True},
                            # 目前使用者可編輯：不列入
                            {"range": {"startRowIndex": 1, "endRowIndex": 2}, "requestingUserCanEdit": True},
                        ],
                        "data": [{}],
                    }
                ]
            }
        )
        with mock.patch.object(http, "_open", rec):
            grid = SheetsGateway().get_grid("tok", SID, "學習單", 10, 8)
        self.assertIn(
            "protectedRanges(range,unprotectedRanges,warningOnly,requestingUserCanEdit)", rec.query()["fields"][0]
        )
        self.assertEqual(
            grid.protected_areas,
            [
                ProtectedArea(GridArea(5, 7, 6, 7)),
                ProtectedArea(GridArea(1, 1, None, None), (GridArea(1, 2, None, 2),)),
            ],
        )
        self.assertTrue(grid.is_protected("G5"))
        self.assertTrue(grid.is_protected("A200"))  # 整張分頁受保護
        self.assertFalse(grid.is_protected("B5"))  # B 欄是例外

    def test_column_protection_with_exception_and_warning_only(self):
        """scenario「讀出受保護範圍」：G 欄受保護但 G7 例外；H 欄只顯示警告。"""
        areas = protected_areas(
            [
                {"range": {"startColumnIndex": 6, "endColumnIndex": 7},
                 "unprotectedRanges": [{"startRowIndex": 6, "endRowIndex": 7, "startColumnIndex": 6, "endColumnIndex": 7}]},
                {"range": {"startColumnIndex": 7, "endColumnIndex": 8}, "warningOnly": True},
            ]
        )
        grid = GridSnapshot(20, 10, protected_areas=areas)
        self.assertTrue(grid.is_protected("G5"))
        self.assertFalse(grid.is_protected("G7"))
        self.assertFalse(grid.is_protected("H5"))
        self.assertFalse(grid.is_protected("bad"))

    def test_no_protection_by_default(self):
        self.assertEqual(protected_areas(None), [])
        self.assertFalse(GridSnapshot(5, 5).is_protected("A1"))


class AnnotatedCellsTests(SimpleTestCase):
    def test_lists_every_role_and_moves_with_rows(self):
        cells = codec.annotated_cells(codec.encode(DOC, 0))
        self.assertEqual(cells["C4"], [("grp001", -1, "S")])
        self.assertEqual(cells["C5"], [("grp001", 0, "Q")])
        self.assertEqual(cells["H6"], [("grp001", 1, "A")])
        self.assertEqual(cells["G13"], [("sgl003", 0, "A")])
        self.assertNotIn("G5", cells)

        fake = FakeGoogle()
        book = fake.add(single_sample())
        token = fake._issue(False).access_token
        fake.replace_metadata(token, book.spreadsheet_id, 0, codec.encode(DOC, 0))
        fake.insert_rows(book.spreadsheet_id, 0, 3, 2)
        moved = codec.annotated_cells(fake.search_metadata(token, book.spreadsheet_id, 0))
        self.assertEqual(moved["G15"], [("sgl003", 0, "A")])

    def test_set_labels(self):
        self.assertEqual(codec.set_labels(codec.encode(DOC, 0)), {"grp001": "1", "sgl002": "Q2", "sgl003": "3"})
        self.assertEqual(codec.set_labels([]), {})


class FakeGoogleProtectionTests(SimpleTestCase):
    def setUp(self):
        self.fake = FakeGoogle()
        self.book = self.fake.add(single_sample())
        self.sid = self.book.spreadsheet_id
        self.token = self.fake._issue(False).access_token

    def test_area_of(self):
        self.assertEqual(area_of("G5"), GridArea(5, 7, 5, 7))
        self.assertEqual(area_of("G5:H6"), GridArea(5, 7, 6, 8))
        self.assertEqual(area_of("G:G"), GridArea(1, 7, None, 7))
        self.assertEqual(area_of("5:6"), GridArea(5, 1, 6, None))

    def test_grid_reports_only_locked_areas(self):
        self.fake.protect(self.sid, 0, area_of("G:G"), exceptions=(area_of("G7"),))
        self.fake.protect(self.sid, 0, area_of("H:H"), warning_only=True)
        self.fake.protect(self.sid, 0, area_of("B:B"), can_edit=True)
        grid = self.fake.get_grid(self.token, self.sid, "學習單", 5, 5)  # 範圍外的保護也會回傳
        self.assertEqual(len(grid.protected_areas), 1)
        self.assertTrue(grid.is_protected("G5"))
        self.assertFalse(grid.is_protected("G7"))
        self.assertFalse(grid.is_protected("H5"))

    def test_protected_write_is_rejected_as_a_whole(self):
        self.fake.protect(self.sid, 0, area_of("G9"))
        sheet = self.book.sheets[0]
        with self.assertRaises(GoogleHttpError) as ctx:
            self.fake.update_values(self.token, self.sid, "學習單", [("G7", "答案一"), ("G9", "答案二")])
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(sheet.text("G7"), "")
        self.assertEqual(self.fake.writes, [])
        self.fake.update_values(self.token, self.sid, "學習單", [("G7", "=1+1")])
        self.assertEqual(sheet.text("G7"), "=1+1")  # 純文字原樣保存
        self.assertEqual(self.fake.writes, [[("G7", "=1+1")]])
