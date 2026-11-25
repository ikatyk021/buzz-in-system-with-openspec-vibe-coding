"""題目管理測試的共用工具：以 FakeGoogle 取代 Google，老師從 localhost 登入。"""

import json
from urllib.parse import parse_qs, urlsplit

from django.test import Client, TestCase
from django.urls import reverse

from core.testing import create_teacher, login_teacher
from google_sheets.testing import FakeGoogleMixin, group_sample, single_sample
from questions.models import ImportDraft

SINGLE_ROWS = (5, 7, 9, 11, 13, 15)


def single(key, q, a, label="", manual=False):
    return {"key": key, "label": label, "labelManual": manual, "kind": "SINGLE", "stemCell": None,
            "parts": [{"questionCell": q, "answerCell": a}]}


def group(key, parts, stem=None, label="", manual=False):
    return {"key": key, "label": label, "labelManual": manual, "kind": "GROUP", "stemCell": stem,
            "parts": [{"questionCell": q, "answerCell": a} for q, a in parts]}


def single_sample_doc():
    """單題範例 6 題：題目 C 欄、作答 G 欄。"""
    return {"questions": [single(f"q{n:03d}", f"C{row}", f"G{row}") for n, row in enumerate(SINGLE_ROWS, 1)]}


def group_sample_doc():
    """題組範例：第 1、2 題各 2 小題（題目 C、作答 H），第 3、4 題單題（作答 G）。"""
    return {
        "questions": [
            group("grp001", [("C5", "H5"), ("C6", "H6")]),
            group("grp002", [("C8", "H8"), ("C9", "H9")]),
            single("sgl003", "C11", "G11"),
            single("sgl004", "C13", "G13"),
        ]
    }


class QuestionTestCase(FakeGoogleMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.teacher = create_teacher()
        self.client = Client(HTTP_HOST="localhost:8000")
        login_teacher(self.client)

    # ---- Google 帳號 ----
    def start_connect(self, client=None):
        response = (client or self.client).post(reverse("google_connect"))
        self.assertEqual(response.status_code, 302)
        auth_url = response["Location"]
        state = parse_qs(urlsplit(auth_url).query)["state"][0]
        return auth_url, state

    def connect_google(self):
        auth_url, state = self.start_connect()
        code = self.google.approve(auth_url)
        return self.client.get(reverse("google_callback"), {"state": state, "code": code})

    # ---- 試算表 ----
    def add_single(self, **kwargs):
        return self.google.add(single_sample(**kwargs))

    def add_group(self, **kwargs):
        return self.google.add(group_sample(**kwargs))

    @staticmethod
    def link(book, gid=None):
        url = f"https://docs.google.com/spreadsheets/d/{book.spreadsheet_id}/edit"
        return url + (f"#gid={gid}" if gid is not None else "")

    def read(self, book=None, link=None, sheet_id=None):
        data = {"link": link if link is not None else self.link(book)}
        if sheet_id is not None:
            data["sheet_id"] = str(sheet_id)
        return self.client.post(reverse("question_read"), data)

    def draft(self) -> ImportDraft:
        return ImportDraft.objects.get(user=self.teacher, status=ImportDraft.Status.OPEN)

    def save(self, doc, revision=None, draft=None, client=None):
        draft = draft or self.draft()
        return (client or self.client).post(
            reverse("question_draft_annotations", args=[draft.id]),
            data=json.dumps({"revision": draft.revision if revision is None else revision, "annotations": doc}),
            content_type="application/json",
        )

    def preview(self, draft=None):
        return self.client.get(reverse("question_draft_preview", args=[(draft or self.draft()).id]))

    def confirm(self, draft=None):
        return self.client.post(reverse("question_draft_confirm", args=[(draft or self.draft()).id]))

    def import_doc(self, book, doc):
        """讀取 → 保存標註 → 確認匯入，回傳確認的回應。"""
        self.read(book)
        self.assertEqual(self.save(doc).status_code, 200)
        return self.confirm()

    def page(self):
        return self.client.get(reverse("teacher_questions"))
