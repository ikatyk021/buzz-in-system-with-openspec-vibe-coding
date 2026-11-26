"""AnnotationCodec 與 FakeGoogle（tasks 2.6、2.7）。"""

import json

from django.test import SimpleTestCase

from google_sheets import codec
from google_sheets.gateway import MetadataEntry
from google_sheets.grid import GridSnapshot
from google_sheets.testing import FakeGoogle, FakeSheet, FakeSpreadsheet, single_sample


def single(key, label, q, a, manual=False):
    return {"key": key, "label": label, "labelManual": manual, "kind": "SINGLE", "stemCell": None,
            "parts": [{"questionCell": q, "answerCell": a}]}


def group(key, label, parts, stem=None):
    return {"key": key, "label": label, "labelManual": False, "kind": "GROUP", "stemCell": stem,
            "parts": [{"questionCell": q, "answerCell": a} for q, a in parts]}


DOC = {
    "questions": [
        group("grp001", "1", [("C5", "H5"), ("C6", "H6")], stem="C4"),
        single("sgl002", "Q2", "C11", "G11", manual=True),
        single("sgl003", "3", "C13", "G13"),
    ]
}
GRID = GridSnapshot(17, 10)


def row_meta(entries, index):
    return [e for e in entries if e.location_type == "ROW" and e.index == index]


class CodecTests(SimpleTestCase):
    def test_encode_format_matches_speckit(self):
        entries = codec.encode(DOC, 0)
        set_entry = next(e for e in entries if e.key == "qimport.set")
        self.assertEqual(
            json.loads(set_entry.value),
            {"v": 1, "qs": [
                {"q": "grp001", "n": "1", "m": 0, "k": "G", "np": 2, "s": 1},
                {"q": "sgl002", "n": "Q2", "m": 1, "k": "S", "np": 1, "s": 0},
                {"q": "sgl003", "n": "3", "m": 0, "k": "S", "np": 1, "s": 0},
            ]},
        )
        row5 = json.loads(row_meta(entries, 4)[0].value)
        self.assertEqual({(i["q"], i["p"], i["r"]) for i in row5}, {("grp001", 0, "Q"), ("grp001", 0, "A")})
        stem = json.loads(row_meta(entries, 3)[0].value)
        self.assertEqual(stem[0]["p"], -1)
        self.assertEqual(stem[0]["r"], "S")
        cols = [e for e in entries if e.key == "qimport.col"]
        self.assertEqual(sorted(e.index for e in cols), [2, 6, 7])  # C、G、H
        anchors = [json.loads(e.value)["c"] for e in cols]
        self.assertEqual(len(set(anchors)), 3)
        self.assertTrue(all(len(a) == 6 for a in anchors))

    def test_round_trip(self):
        doc, warnings = codec.decode(codec.encode(DOC, 0), GRID)
        self.assertEqual(doc, DOC)
        self.assertEqual(warnings, [])

    def test_inserted_rows_move_annotations(self):
        fake = FakeGoogle()
        book = fake.add(single_sample())
        fake.spreadsheets[book.spreadsheet_id].metadata = []
        token = fake._issue(False).access_token
        fake.replace_metadata(token, book.spreadsheet_id, 0, codec.encode({"questions": [single("aaaa", "1", "C5", "G5")]}, 0))
        fake.insert_rows(book.spreadsheet_id, 0, 3, 2)
        entries = fake.search_metadata(token, book.spreadsheet_id, 0)
        doc, warnings = codec.decode(entries, GRID)
        self.assertEqual(doc["questions"][0]["parts"][0], {"questionCell": "C7", "answerCell": "G7"})
        self.assertEqual(warnings, [])

    def test_deleted_column_reports_missing(self):
        entries = codec.encode(DOC, 0)
        entries = [e for e in entries if not (e.key == "qimport.col" and e.index == 6)]  # 刪掉 G 欄的錨點
        doc, warnings = codec.decode(entries, GRID)
        self.assertIsNone(doc["questions"][1]["parts"][0]["answerCell"])
        self.assertEqual(doc["questions"][1]["parts"][0]["questionCell"], "C11")
        messages = [w["message"] for w in warnings]
        self.assertIn("第 Q2 題的作答格已不存在，請重新指定", messages)
        self.assertIn("第 3 題的作答格已不存在，請重新指定", messages)
        self.assertTrue(all(w["code"] == "RESTORED_CELL_MISSING" for w in warnings))

    def test_two_annotations_in_one_cell(self):
        entries = codec.encode(DOC, 0)
        # 把第 3 題作答格的標註改到第 2 題作答格那一列（G11）
        rows = {e.index: json.loads(e.value) for e in entries if e.key == "qimport.row"}
        moved = [i for i in rows[12] if i["r"] == "A"]
        rows[12] = [i for i in rows[12] if i["r"] != "A"]
        rows[10] += moved
        entries = [e for e in entries if e.key != "qimport.row"] + [
            MetadataEntry("qimport.row", json.dumps(v), "ROW", 0, k) for k, v in rows.items()
        ]
        doc, warnings = codec.decode(entries, GRID)
        self.assertIsNone(doc["questions"][1]["parts"][0]["answerCell"])
        self.assertIsNone(doc["questions"][2]["parts"][0]["answerCell"])
        self.assertEqual(warnings[0]["code"], "RESTORED_CONFLICT")
        self.assertIn("G11", warnings[0]["message"])

    def test_no_or_broken_set_restores_nothing(self):
        self.assertEqual(codec.decode([], GRID), ({"questions": []}, []))
        broken = [MetadataEntry("qimport.set", "not json", "SHEET", 0)]
        self.assertEqual(codec.decode(broken, GRID), ({"questions": []}, []))

    def test_fingerprint_ignores_order(self):
        entries = codec.encode(DOC, 0)
        self.assertEqual(codec.fingerprint(entries), codec.fingerprint(list(reversed(entries))))
        moved = [MetadataEntry(e.key, e.value, e.location_type, e.sheet_id, (e.index or 0) + 1) if e.key == "qimport.row" else e for e in entries]
        self.assertNotEqual(codec.fingerprint(entries), codec.fingerprint(moved))


class LocateTests(SimpleTestCase):
    """google-sheets-integration spec「依標註定位作答格」。"""

    def test_found_after_inserting_rows(self):
        fake = FakeGoogle()
        book = fake.add(single_sample())
        token = fake._issue(False).access_token
        fake.replace_metadata(token, book.spreadsheet_id, 0, codec.encode({"questions": [single("aaaa", "1", "C5", "G5")]}, 0))
        fake.insert_rows(book.spreadsheet_id, 0, 3, 2)
        result = codec.locate(fake.search_metadata(token, book.spreadsheet_id, 0), [("aaaa", 0)])
        self.assertEqual(result, [codec.SlotLocation("aaaa", 0, codec.FOUND, "G7")])

    def test_not_found_and_duplicated(self):
        entries = codec.encode(DOC, 0)
        no_g = [e for e in entries if not (e.key == "qimport.col" and e.index == 6)]
        result = codec.locate(no_g, [("sgl003", 0), ("grp001", 1), ("zzzz", 0)])
        self.assertEqual([r.status for r in result], [codec.NOT_FOUND, codec.FOUND, codec.NOT_FOUND])
        self.assertEqual(result[1].cell, "H6")
        self.assertIsNone(result[0].cell)

        # 同一作答格的標註出現在兩列（例如老師複製貼上了整列）
        dup = list(entries) + [
            MetadataEntry("qimport.row", next(e.value for e in entries if e.key == "qimport.row" and e.index == 10), "ROW", 0, 15)
        ]
        result = codec.locate(dup, [("sgl002", 0), ("sgl003", 0)])
        self.assertEqual(result[0], codec.SlotLocation("sgl002", 0, codec.DUPLICATED, None))
        self.assertEqual(result[1].status, codec.FOUND)

    def test_cell_shared_with_other_role_is_duplicated(self):
        doc = {"questions": [single("aaaa", "1", "C5", "G5"), single("bbbb", "2", "C7", "G7")]}
        entries = codec.encode(doc, 0)
        rows = {e.index: json.loads(e.value) for e in entries if e.key == "qimport.row"}
        rows[4] += [dict(i) for i in rows[6] if i["r"] == "A"]  # 第 2 題作答格的標註也落在 G5
        entries = [e for e in entries if e.key != "qimport.row"] + [
            MetadataEntry("qimport.row", json.dumps(v), "ROW", 0, k) for k, v in rows.items()
        ]
        result = codec.locate(entries, [("aaaa", 0)])
        self.assertEqual(result[0].status, codec.DUPLICATED)

    def test_old_keys_not_found_after_reimport(self):
        old = codec.encode({"questions": [single("old1", "1", "C5", "G5")]}, 0)
        new = codec.encode({"questions": [single("new1", "1", "C5", "G5")]}, 0)
        self.assertEqual(codec.locate(new, [("old1", 0)])[0].status, codec.NOT_FOUND)
        self.assertEqual(codec.locate(old, [("old1", 0)])[0].status, codec.FOUND)


class FakeGoogleTests(SimpleTestCase):
    def setUp(self):
        self.fake = FakeGoogle()
        self.book = self.fake.add(single_sample())
        self.sid = self.book.spreadsheet_id
        self.token = self.fake._issue(False).access_token

    def test_metadata_moves_and_disappears_with_rows_and_columns(self):
        entries = codec.encode({"questions": [single("aaaa", "1", "C5", "G5")]}, 0)
        self.fake.replace_metadata(self.token, self.sid, 0, entries)
        self.fake.insert_columns(self.sid, 0, 1, 1)
        cols = sorted(m.index for m in self.fake.our_metadata(self.sid) if m.location_type == "COLUMN")
        self.assertEqual(cols, [3, 7])  # C→D、G→H
        self.assertEqual(self.book.sheets[0].text("D5"), "測試題目 1：請說明虛構概念 1。")
        self.fake.delete_columns(self.sid, 0, 8, 1)  # 刪掉 H（原 G）欄
        cols = sorted(m.index for m in self.fake.our_metadata(self.sid) if m.location_type == "COLUMN")
        self.assertEqual(cols, [3])
        self.fake.delete_rows(self.sid, 0, 5, 1)
        self.assertEqual([m for m in self.fake.our_metadata(self.sid) if m.location_type == "ROW"], [])

    def test_other_projects_metadata_is_invisible_and_kept(self):
        foreign = MetadataEntry("qimport.set", '{"v":1,"qs":[]}', "SHEET", 0)
        self.fake.add_foreign_metadata(self.sid, foreign)
        self.assertEqual(self.fake.search_metadata(self.token, self.sid, 0), [])
        self.fake.replace_metadata(self.token, self.sid, 0, codec.encode(DOC, 0))
        self.assertEqual(len([m for m in self.book.metadata if m.project == "speckit"]), 1)

    def test_permissions_and_injected_errors(self):
        view_only = self.fake.add(FakeSpreadsheet("viewonly" + "x" * 20, "唯讀", [FakeSheet(0, "學習單")], permission="view"))
        self.fake.get_spreadsheet(self.token, view_only.spreadsheet_id)
        from google_sheets.http import GoogleHttpError

        with self.assertRaises(GoogleHttpError) as ctx:
            self.fake.replace_metadata(self.token, view_only.spreadsheet_id, 0, [])
        self.assertEqual(ctx.exception.status, 403)
        self.fake.fail("get_grid", 0, "TIMEOUT")
        with self.assertRaises(GoogleHttpError):
            self.fake.get_grid(self.token, self.sid, "學習單", 10, 10)
        self.fake.get_grid(self.token, self.sid, "學習單", 10, 10)  # 只失敗一次
        with self.assertRaises(GoogleHttpError) as ctx:
            self.fake.get_spreadsheet("unknown-token", self.sid)
        self.assertEqual(ctx.exception.status, 401)
