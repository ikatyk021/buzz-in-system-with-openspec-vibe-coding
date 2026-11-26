"""最近一場活動的有效結果（design D2；寫回與 CSV 共用）。

- 「已結束」的題目只讀已結束且未作廢的輪次（activity-control「輪次與作廢」）。
- 「作答中」「未開放」的題目不讀任何輪次（含已作廢的舊輪次），不提供任何送出內容。
- 不讀送出者：CSV 不含學生個資，寫回也不需要。
- 以固定次數的查詢一次取得所有題目、小題、輪次、參與組別、送出與小題答案（SC-009）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db.models import Prefetch

from activities import services as activity_services
from activities.models import Activity, ActivityQuestion, QuestionRound, Submission
from activities.views_model import elapsed_text

CLOSED = ActivityQuestion.Status.CLOSED
ANSWERING = ActivityQuestion.Status.ANSWERING
NOT_OPENED = ActivityQuestion.Status.NOT_OPENED


@dataclass(frozen=True)
class PartInfo:
    part_index: int
    part_label: str | None  # 題組「（1）」…；單題為 None
    answer_cell: str  # 匯入當下的作答格位置（找不到標註時的後備位置）


@dataclass(frozen=True)
class SubmissionResult:
    group_number: int
    rank: int
    elapsed: str  # 距題目開放的秒數，四捨五入到 0.1（與監控看板相同）
    answers: dict[int, str]  # part_index → 答案


@dataclass(frozen=True)
class QuestionOutcome:
    question_id: int
    position: int
    question_key: str
    label: str
    kind: str
    status: str
    round_number: int | None = None
    parts: list[PartInfo] = field(default_factory=list)
    participants: list[int] = field(default_factory=list)
    submissions: list[SubmissionResult] = field(default_factory=list)

    @property
    def title(self) -> str:
        return f"第 {self.label} 題"

    @property
    def is_group(self) -> bool:
        return self.kind == ActivityQuestion.Kind.GROUP

    @property
    def winner(self) -> SubmissionResult | None:
        return next((s for s in self.submissions if s.rank == 1), None)

    def part_title(self, part: PartInfo) -> str:
        """「第 3 題（2）」；單題為「第 3 題」。"""
        return self.title + ((part.part_label or "") if self.is_group else "")


def latest_activity() -> Activity | None:
    """最近一場活動：進行中的活動，或沒有進行中的活動時最近結束的一場。"""
    return activity_services.latest_activity()


def outcomes(activity: Activity) -> list[QuestionOutcome]:
    submissions = Submission.objects.order_by("rank").prefetch_related("parts")
    valid_rounds = QuestionRound.objects.filter(closed_at__isnull=False, voided=False).prefetch_related(
        "participants", Prefetch("submissions", queryset=submissions)
    )
    questions = activity.questions.order_by("position").prefetch_related(
        "parts", Prefetch("rounds", queryset=valid_rounds, to_attr="valid_rounds")
    )
    result = []
    for q in questions:
        parts = [PartInfo(p.part_index, p.part_label, p.answer_cell) for p in q.parts.all()]
        base = dict(
            question_id=q.pk,
            position=q.position,
            question_key=q.question_key,
            label=q.label,
            kind=q.kind,
            status=q.status,
            parts=parts,
        )
        rnd = q.valid_rounds[0] if q.status == CLOSED and q.valid_rounds else None
        if rnd is None:
            result.append(QuestionOutcome(**base))
            continue
        result.append(
            QuestionOutcome(
                **base,
                round_number=rnd.number,
                participants=[p.group_number for p in rnd.participants.all()],
                submissions=[
                    SubmissionResult(
                        group_number=s.group_number,
                        rank=s.rank,
                        elapsed=elapsed_text(rnd.opened_at, s.received_at),
                        answers={sp.part_index: sp.answer for sp in s.parts.all()},
                    )
                    for s in rnd.submissions.all()
                ],
            )
        )
    return result
