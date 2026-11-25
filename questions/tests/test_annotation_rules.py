"""標註規則（questions/annotation.py，task 4.2；question-annotation spec 各需求）。"""

from django.test import SimpleTestCase

from google_sheets.grid import GridSnapshot
from questions import annotation

from .helpers import group, single

GRID = GridSnapshot(
    20,
    10,
    cells={
        "C4": ("共同題幹", False),
        "C5": ("題目一", False),
        "C6": ("題目二", False),
        "C7": ("#REF!", True),
        "C9": ("x" * 2001, False),
        "G5": ("已有答案", False),
    },
    merges=[("C5", "F5"), ("G5", "H5")],
    hidden_rows=[6],
)


def codes(result, kind="issues"):
    return [i["code"] for i in result[kind]]


class ValidateTests(SimpleTestCase):
    def check(self, doc, complete=False):
        return annotation.validate(annotation.prepare(doc, GRID), GRID, complete=complete)

    def test_valid_single(self):
        result = self.check({"questions": [single("aaaa", "C5", "G8")]}, complete=True)
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["totalIssues"], 0)

    def test_role_conflict_and_same_cell(self):
        doc = {"questions": [single("aaaa", "C5", "G8"), single("bbbb", "C6", "H5")]}
        result = self.check(doc)
        self.assertEqual(codes(result), [])  # H5 正規化為 G5…
        doc = {"questions": [single("aaaa", "C5", "G5"), single("bbbb", "C6", "H5")]}
        result = self.check(doc)
        self.assertEqual(codes(result), ["CELL_ROLE_CONFLICT"])
        self.assertEqual(result["issues"][0]["message"], "G5 已是第 1 題的作答格，請先移除原本的標註")
        result = self.check({"questions": [single("aaaa", "C5", "E5")]})
        self.assertEqual(codes(result), ["SAME_CELL_QA"])
        self.assertIn("題目格與作答格不能是同一格（C5）", result["issues"][0]["message"])

    def test_question_text_rules(self):
        result = self.check({"questions": [single("aaaa", "C8", "G8")]})
        self.assertEqual(result["issues"][0]["message"], "C8 沒有文字，題目格必須有內容")
        result = self.check({"questions": [single("aaaa", "C7", "G8")]})
        self.assertEqual(codes(result), ["QUESTION_TEXT_ERROR_VALUE"])
        result = self.check({"questions": [single("aaaa", "C9", "G8")]})
        self.assertEqual(codes(result), ["QUESTION_TEXT_TOO_LONG"])
        result = self.check({"questions": [single("aaaa", "C5", "K30")]})
        self.assertEqual(codes(result), ["CELL_OUT_OF_RANGE"])

    def test_warnings(self):
        doc = {"questions": [single("aaaa", "C6", "G5"), group("bbbb", [("C5", "G8")])]}
        result = self.check(doc)
        self.assertEqual(codes(result), [])
        self.assertEqual(sorted(codes(result, "warnings")), ["ANSWER_HAS_CONTENT", "CELL_HIDDEN", "GROUP_SINGLE_PART"])
        has_content = next(w for w in result["warnings"] if w["code"] == "ANSWER_HAS_CONTENT")
        self.assertEqual(has_content["message"], "第 1 題的作答格 G5 已有內容")

    def test_labels(self):
        doc = {"questions": [single("aaaa", "C5", "G8", "Q1", True), single("bbbb", "C6", "G9", " Q1 ", True)]}
        result = self.check(doc)
        self.assertEqual(codes(result), ["LABEL_DUPLICATE"])
        self.assertEqual(result["issues"][0]["message"], "題號「Q1」重複")
        self.assertEqual(result["issues"][0]["questionKey"], "bbbb")
        doc = {"questions": [single("aaaa", "C5", "G8", "x" * 21, True), single("bbbb", "C6", "G9", "  ", True)]}
        self.assertEqual(codes(self.check(doc)), ["LABEL_INVALID", "LABEL_INVALID"])

    def test_shapes_and_limits(self):
        bad_single = single("aaaa", "C5", "G8")
        bad_single["parts"].append({"questionCell": "C6", "answerCell": "G9"})
        self.assertIn("SINGLE_SHAPE_INVALID", codes(self.check({"questions": [bad_single]})))
        many = group("bbbb", [(None, None)] * 11)
        self.assertIn("TOO_MANY_PARTS", codes(self.check({"questions": [many]})))
        too_many = {"questions": [single(f"k{n:04d}", None, None) for n in range(201)]}
        self.assertIn("TOO_MANY_QUESTIONS", codes(self.check(too_many)))

    def test_completeness_only_when_complete(self):
        doc = {"questions": [single("aaaa", "C5", None), single("bbbb", None, "G9"), group("cccc", [])]}
        self.assertEqual(codes(self.check(doc)), [])
        result = self.check(doc, complete=True)
        self.assertEqual(codes(result), ["MISSING_ANSWER_CELL", "MISSING_QUESTION_CELL", "GROUP_WITHOUT_PARTS"])
        self.assertEqual(result["issues"][0]["message"], "第 1 題缺少作答格")
        self.assertEqual(codes(self.check({"questions": []}, complete=True)), ["NO_QUESTIONS"])

    def test_issue_list_is_capped_at_50(self):
        doc = {"questions": [single(f"k{n:04d}", None, None) for n in range(60)]}
        result = self.check(doc, complete=True)
        self.assertEqual(len(result["issues"]), 50)
        self.assertEqual(result["totalIssues"], 120)

    def test_group_part_titles(self):
        doc = {"questions": [group("aaaa", [("C5", None), ("C6", None)])]}
        result = self.check(doc, complete=True)
        self.assertEqual([i["message"] for i in result["issues"]], ["第 1 題（1）缺少作答格", "第 1 題（2）缺少作答格"])


class PrepareTests(SimpleTestCase):
    def test_auto_number_keeps_manual_labels(self):
        doc = {"questions": [single("aaaa", "C5", "G8", "9"), single("bbbb", "C6", "G9", "Q2", True), single("cccc", None, None, "1")]}
        prepared = annotation.prepare(doc, GRID)
        self.assertEqual([q["label"] for q in prepared["questions"]], ["1", "Q2", "3"])

    def test_normalizes_merged_cells(self):
        prepared = annotation.prepare({"questions": [single("aaaa", "F5", "H5")]}, GRID)
        self.assertEqual(prepared["questions"][0]["parts"][0], {"questionCell": "C5", "answerCell": "G5"})


class CleanDocumentTests(SimpleTestCase):
    def test_rejects_bad_shapes(self):
        bad = [
            None,
            {"questions": "x"},
            {"questions": [{"key": "AB", "label": "", "labelManual": False, "kind": "SINGLE", "stemCell": None, "parts": []}]},
            {"questions": [single("aaaa", "g5", None)]},
            {"questions": [single("aaaa", "C5", None), single("aaaa", "C6", None)]},
            {"questions": [{**single("aaaa", "C5", None), "kind": "OTHER"}]},
            {"questions": [group("aaaa", [(None, None)] * 11)]},
            {"questions": [single(f"k{n:04d}", None, None) for n in range(201)]},
        ]
        for raw in bad:
            with self.assertRaises(annotation.AnnotationFormatError):
                annotation.clean_document(raw)

    def test_drops_unknown_fields(self):
        raw = {"questions": [{**single("aaaa", "C5", "G5"), "extra": 1}], "other": 2}
        self.assertEqual(annotation.clean_document(raw), {"questions": [single("aaaa", "C5", "G5")]})
