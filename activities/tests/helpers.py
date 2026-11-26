"""搶答活動測試的共用工具（design D14）。

- 題目集直接寫入 `questions` 的資料表（不經 Google），欄位與 change 2 匯入後的內容相同。
- 時間以 `activities.clock.now` 的替身控制，可前進任意秒數。
- 密碼一律由 core.testing 從 settings 讀取（settings_test 於執行時隨機產生）。
"""

import json
import uuid
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from unittest import mock

from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import User
from activities import presence, services
from activities.models import Activity, ActivityQuestion
from core.testing import create_student, create_teacher, set_group_count
from questions.models import AnswerSlot, QuestionSet, QuestionSetQuestion

T0 = datetime(2026, 11, 26, 2, 0, 0, tzinfo=dt_timezone.utc)


class FakeClock:
    def __init__(self, start=T0):
        self.current = start

    def __call__(self):
        return self.current

    def advance(self, seconds: float):
        self.current += timedelta(seconds=seconds)
        return self.current


def single(text):
    return ("SINGLE", None, [text])


def group(stem, *texts):
    return ("GROUP", stem, list(texts))


DEFAULT_QUESTIONS = [single(f"第 {n} 題的題目") for n in range(1, 7)]


def make_question_set(teacher, questions=None, *, spreadsheet_title="期中複習", sheet_title="學習單", sheet_id=0):
    """建立題目集（單例 id=1，取代原本的）。questions 為 single()／group() 的清單。"""
    questions = questions or DEFAULT_QUESTIONS
    QuestionSet.objects.all().delete()
    slot_count = sum(len(q[2]) for q in questions)
    spreadsheet_id = "sheet" + uuid.uuid4().hex[:12]
    qs = QuestionSet.objects.create(
        spreadsheet_id=spreadsheet_id,
        spreadsheet_title=spreadsheet_title,
        sheet_id=sheet_id,
        sheet_title=sheet_title,
        source_url=f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit#gid={sheet_id}",
        question_count=len(questions),
        slot_count=slot_count,
        imported_at=T0,
        imported_by=teacher,
        draft_id=uuid.uuid4(),
    )
    row = 5
    for position, (kind, stem, texts) in enumerate(questions, start=1):
        question = QuestionSetQuestion.objects.create(
            question_set=qs,
            position=position,
            question_key=f"q{position:03d}",
            label=str(position),
            kind=kind,
            stem_text=stem,
            stem_cell=f"B{row}" if stem else None,
        )
        for index, text in enumerate(texts):
            AnswerSlot.objects.create(
                question=question,
                part_index=index,
                part_label=f"（{index + 1}）" if kind == "GROUP" else None,
                question_text=text,
                question_cell=f"C{row}",
                answer_cell=f"G{row}",
            )
            row += 1
    return qs


def make_groups(*sizes, group_count=None):
    """依序建立各組的學生：make_groups(1, 1, 1) 建立第 1–3 組各 1 人。回傳 {組號: [學生…]}。"""
    set_group_count(group_count if group_count is not None else len(sizes))
    members = {}
    serial = 0
    for number, size in enumerate(sizes, start=1):
        members[number] = []
        for _ in range(size):
            serial += 1
            members[number].append(create_student(f"B{1100 + serial}", f"學生{serial}", group=number))
    return members


class ActivityTestCase(TestCase):
    """已有老師、6 題題目集與 4 組各 1 人；時間固定在 T0，可用 self.clock.advance() 前進。"""

    group_sizes = (1, 1, 1, 1)
    questions = None

    def setUp(self):
        super().setUp()
        self.clock = FakeClock()
        patcher = mock.patch("activities.clock.now", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 在線紀錄在記憶體中，測試之間不能互相影響（activity-extras design D10）
        presence.reset()
        self.addCleanup(presence.reset)
        self.teacher = create_teacher()
        self.question_set = make_question_set(self.teacher, self.questions)
        self.members = make_groups(*self.group_sizes)

    # ---- 服務層捷徑 ----
    def start(self) -> Activity:
        return services.start_activity(self.teacher)

    def q(self, position, activity=None) -> ActivityQuestion:
        activity = activity or services.open_activity() or services.latest_activity()
        return activity.questions.get(position=position)

    def open(self, position, seconds=60):
        return services.open_question(self.teacher, self.q(position).pk, str(seconds))

    def close(self, position):
        return services.close_question(self.teacher, self.q(position).pk)

    def submit(self, group_number, position, *answers, member=0):
        question = self.q(position)
        student = self.members[group_number][member]
        return services.submit_answer(student, question.pk, None, list(answers) or ["答案"])

    def student(self, group_number, member=0) -> User:
        return self.members[group_number][member]

    # ---- 用戶端 ----
    def teacher_client(self) -> Client:
        client = Client()
        client.force_login(self.teacher)
        return client

    def student_client(self, group_number=1, member=0) -> Client:
        client = Client()
        client.force_login(self.members[group_number][member])
        return client

    @staticmethod
    def json(response):
        return json.loads(response.content.decode())

    def teacher_state(self, client, version=""):
        return self.json(client.get(reverse("activity_teacher_state"), {"v": version}))

    def student_state(self, client, version=""):
        return self.json(client.get(reverse("student_buzzer_state"), {"v": version}))
