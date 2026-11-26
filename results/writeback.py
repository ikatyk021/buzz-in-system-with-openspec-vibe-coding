"""把搶答成功組別的答案寫回本場活動的學習單（answer-writeback spec；design D3～D6）。

- 預覽：讀取目標分頁一次（格子、合併、隱藏、受保護範圍與本系統標註），以 `codec.locate` 定位作答格，
  比對目前內容。預覽只存在記憶體，每位老師保留最新一份，15 分鐘後失效（D4）。
- 確認：在鎖內檢查與設定狀態（連點或多裝置只寫一次）→ 重新讀取並比對 → 依覆蓋選項與勾選決定寫入計畫 →
  先檢查受保護範圍 → 以單一 RAW 批次寫入。任何錯誤都不會留下只寫一半的試算表。
- 紀錄只寫計數與錯誤代碼，不含答案、試算表內容或權杖（D9）。
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from activities import clock
from activities.models import Activity
from activities.services import group_name
from google_sheets import codec
from google_sheets.errors import SheetsError
from google_sheets.grid import GridSnapshot, is_valid_cell_ref
from google_sheets.services import SheetData, SheetsService

from . import reader
from .errors import WritebackError, from_sheets_error
from .models import ExportEvent

logger = logging.getLogger("results")

PREVIEW_TTL = timedelta(minutes=15)
MAX_FALLBACKS = 2000
PREVIEW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{12}$")

# 項目狀態（answer-writeback「預覽項目的狀態」）
EMPTY = "EMPTY"
OVERWRITE = "OVERWRITE"
SAME = "SAME_CONTENT"
MISSING = "ANNOTATION_MISSING"
DUPLICATED = "ANNOTATION_DUPLICATED"
STATUS_TEXT = {
    EMPTY: "空白，將寫入",
    OVERWRITE: "已有內容，將覆蓋",
    SAME: "已是相同內容，不需寫入",
    MISSING: "找不到作答格標註",
    DUPLICATED: "作答格標註重複",
}

# 不寫入的題目
SKIP_TEXT = {
    "NO_WINNER": "無組別送出，不寫入",
    "NOT_OPENED": "未開放，不寫入",
    "ANSWERING": "作答中，結束後才可寫回",
}

# 覆蓋選項
OVERWRITE_ALL = "OVERWRITE_ALL"
SKIP_NON_EMPTY = "SKIP_NON_EMPTY"

# 略過原因（依結果顯示的順序）
NON_EMPTY = "NON_EMPTY"
REASON_TEXT = {NON_EMPTY: "已有內容", MISSING: "找不到標註", DUPLICATED: "標註重複"}

READY, WRITING, DONE = "READY", "WRITING", "DONE"


def content_status(current: str, answer: str) -> str:
    """去除前後空白後為空 → 空白；與答案（同樣去除前後空白）相同 → 已是相同內容；其餘 → 將覆蓋。"""
    text = current.strip()
    if not text:
        return EMPTY
    return SAME if text == answer.strip() else OVERWRITE


@dataclass(frozen=True)
class Item:
    key: str  # "<題目 key>:<小題序>"
    question_id: int
    question_label: str
    question_title: str  # 「第 3 題」
    title: str  # 「第 3 題（2）」；單題同 question_title
    winner_group: int
    answer: str
    status: str
    cell: str | None = None  # 依標註找到的位置（合併格正規化為左上角）
    fallback_cell: str | None = None  # 匯入當下的位置（同樣正規化）
    fallback_blocked: str | None = None  # 匯入時位置不可寫入的原因
    current: str = ""  # 位置（找不到標註時為匯入時位置）目前顯示的文字
    hidden: bool = False

    @property
    def winner_name(self) -> str:
        return group_name(self.winner_group)

    @property
    def status_text(self) -> str:
        return STATUS_TEXT[self.status]

    @property
    def current_text(self) -> str:
        """畫面上的「目前內容」：空白時顯示「（空白）」。"""
        return self.current if self.current.strip() else "（空白）"

    @property
    def tickable(self) -> bool:
        return self.status == MISSING and bool(self.fallback_cell) and not self.fallback_blocked

    @property
    def fallback_overwrites(self) -> bool:
        """勾選匯入時位置後會覆蓋既有內容。"""
        return self.tickable and content_status(self.current, self.answer) == OVERWRITE

    def compare_key(self) -> tuple:
        return (self.status, self.cell, self.current, self.fallback_cell, self.fallback_blocked)


@dataclass(frozen=True)
class SkippedQuestion:
    title: str
    reason: str

    @property
    def text(self) -> str:
        return SKIP_TEXT[self.reason]


@dataclass
class Outcome:
    written_cells: int
    written_questions: int
    overwritten: int
    skipped: list[tuple[str, int]]  # [(原因, 格數)]，只列大於 0 的
    url: str

    @property
    def skipped_cells(self) -> int:
        return sum(n for _r, n in self.skipped)

    @property
    def text(self) -> str:
        """「已寫回 N 格（M 題），其中 K 格覆蓋既有內容；略過 S 格（已有內容 X、…）」。"""
        out = f"已寫回 {self.written_cells} 格（{self.written_questions} 題）"
        if self.overwritten:
            out += f"，其中 {self.overwritten} 格覆蓋既有內容"
        if self.skipped:
            reasons = "、".join(f"{REASON_TEXT[r]} {n}" for r, n in self.skipped)
            out += f"；略過 {self.skipped_cells} 格（{reasons}）"
        return out


@dataclass
class Preview:
    preview_id: str
    teacher_id: int
    activity_id: int
    spreadsheet_id: str
    sheet_id: int
    source_url: str
    spreadsheet_title: str  # 預覽當下的名稱（顯示用）
    sheet_title: str
    created_at: datetime
    results: dict[int, tuple]  # question_id → (題目標題, (狀態, 有效輪次, 搶答成功組號))
    items: list[Item]
    skipped: list[SkippedQuestion]
    state: str = READY
    outcome: Outcome | None = None

    @property
    def target_text(self) -> str:
        return f"{self.spreadsheet_title}／{self.sheet_title}"

    def count(self, *statuses) -> int:
        return sum(1 for i in self.items if i.status in statuses)

    @property
    def summary_text(self) -> str:
        return (
            f"{self.count(EMPTY)} 格將寫入空白格、{self.count(OVERWRITE)} 格將覆蓋既有內容、"
            f"{self.count(SAME)} 格已是相同內容、{self.count(MISSING, DUPLICATED)} 格無法定位"
        )

    @property
    def has_overwrite(self) -> bool:
        return self.count(OVERWRITE) > 0

    @property
    def may_need_mode(self) -> bool:
        """畫面是否要放覆蓋選項：有將覆蓋的項目，或有勾選後會覆蓋的匯入時位置。"""
        return self.has_overwrite or any(i.fallback_overwrites for i in self.items)


# ---------------------------------------------------------------- 記憶體中的預覽（D4）


class _Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.previews: dict[str, Preview] = {}
        self.writing = False

    def purge(self, now):
        for pid, p in list(self.previews.items()):
            if p.state != WRITING and now - p.created_at > PREVIEW_TTL:
                del self.previews[pid]


_store = _Store()


def reset():
    """清除所有預覽（測試用；也等同伺服器重新啟動）。"""
    global _store
    _store = _Store()


# ---------------------------------------------------------------- 讀取與定位（D3）


def _read(teacher, activity: Activity, *, confirming: bool) -> SheetData:
    try:
        return SheetsService().read_sheet(teacher, activity.spreadsheet_id, activity.sheet_id)
    except SheetsError as err:
        raise from_sheets_error(
            err, spreadsheet_title=activity.spreadsheet_title, sheet_title=activity.sheet_title, confirming=confirming
        ) from None


def _text(grid: GridSnapshot, cell: str | None) -> str:
    return grid.cell_at(cell)[0] if cell else ""


def _result_keys(outcomes: list[reader.QuestionOutcome]) -> dict[int, tuple]:
    return {
        o.question_id: (o.title, (o.status, o.round_number, o.winner.group_number if o.winner else None))
        for o in outcomes
    }


def _skipped(outcomes: list[reader.QuestionOutcome]) -> list[SkippedQuestion]:
    out = []
    for o in outcomes:
        if o.status == reader.NOT_OPENED:
            out.append(SkippedQuestion(o.title, "NOT_OPENED"))
        elif o.status == reader.ANSWERING:
            out.append(SkippedQuestion(o.title, "ANSWERING"))
        elif o.winner is None:
            out.append(SkippedQuestion(o.title, "NO_WINNER"))
    return out


def resolve_items(outcomes: list[reader.QuestionOutcome], sheet: SheetData) -> list[Item]:
    """每個搶答成功題目的每個小題一項（預覽與確認前的重新比對共用）。"""
    grid = sheet.grid
    winners = [o for o in outcomes if o.winner]
    slots = [(o.question_key, p.part_index) for o in winners for p in o.parts]
    located = {(loc.question_key, loc.part_index): loc for loc in codec.locate(sheet.metadata, slots)}

    items: list[Item] = []
    for o in winners:
        for part in o.parts:
            loc = located[(o.question_key, part.part_index)]
            answer = o.winner.answers.get(part.part_index, "")
            base = dict(
                key=f"{o.question_key}:{part.part_index}",
                question_id=o.question_id,
                question_label=o.label,
                question_title=o.title,
                title=o.part_title(part),
                winner_group=o.winner.group_number,
                answer=answer,
            )
            if loc.status == codec.FOUND:
                cell = grid.normalize(loc.cell)
                current = _text(grid, cell)
                items.append(
                    Item(**base, status=content_status(current, answer), cell=cell, current=current,
                         hidden=grid.is_hidden(cell))
                )
            elif loc.status == codec.DUPLICATED:
                items.append(Item(**base, status=DUPLICATED))
            else:
                fallback = grid.normalize(part.answer_cell) if is_valid_cell_ref(part.answer_cell) else None
                items.append(
                    Item(**base, status=MISSING, fallback_cell=fallback, current=_text(grid, fallback),
                         hidden=grid.is_hidden(fallback) if fallback else False)
                )
    return _block_fallbacks(items, outcomes, sheet)


def _block_fallbacks(items: list[Item], outcomes, sheet: SheetData) -> list[Item]:
    """匯入時位置目前是本系統標註所在的格子，或與另一項的匯入時位置相同時，不可勾選（使用者決定）。"""
    grid = sheet.grid
    owners: dict[str, list[tuple[str, int, str]]] = {}
    for cell, slots in codec.annotated_cells(sheet.metadata).items():
        owners.setdefault(grid.normalize(cell), []).extend(slots)
    labels = codec.set_labels(sheet.metadata)
    by_key = {o.question_key: o for o in outcomes}
    same_spot = Counter(i.fallback_cell for i in items if i.status == MISSING and i.fallback_cell)

    def owner_text(key: str, part: int, role: str) -> str:
        outcome = by_key.get(key)
        if outcome is not None:
            title = outcome.title
            if outcome.is_group and part >= 0:
                title += codec.part_label(part)
        elif key in labels:
            title = f"第 {labels[key]} 題"
        else:
            title = "其他題目"
        return f"{title}的{codec.ROLE_TEXT[role]}"

    out = []
    for item in items:
        cell = item.fallback_cell
        if item.status != MISSING or not cell:
            out.append(item)
            continue
        reason = None
        if cell in owners:
            key, part, role = owners[cell][0]
            reason = f"匯入時位置 {cell} 目前是{owner_text(key, part, role)}，無法寫入"
        elif same_spot[cell] > 1:
            other = next(j for j in items if j is not item and j.status == MISSING and j.fallback_cell == cell)
            reason = f"匯入時位置 {cell} 與{other.title}的匯入時位置相同，無法寫入"
        out.append(replace(item, fallback_blocked=reason))
    return out


# ---------------------------------------------------------------- 預覽


def preview(teacher) -> Preview:
    activity = reader.latest_activity()
    if activity is None:
        raise WritebackError("NO_ACTIVITY_RESULTS")
    outcomes = reader.outcomes(activity)
    if not any(o.winner for o in outcomes):
        raise WritebackError("NOTHING_TO_WRITE")  # 不連線 Google

    sheet = _read(teacher, activity, confirming=False)
    items = resolve_items(outcomes, sheet)
    if items and all(i.status == MISSING for i in items):
        target = f"{activity.spreadsheet_title}／{activity.sheet_title}"
        raise WritebackError(
            "NOT_THIS_SHEET", hint=f"請確認是否為本場活動使用的學習單：{target}", sheet_link=(target, activity.source_url)
        )

    now = clock.now()
    with _store.lock:
        _store.purge(now)
        for pid, p in list(_store.previews.items()):
            if p.teacher_id == teacher.pk and p.state != WRITING:  # 每位老師只保留最新一份
                del _store.previews[pid]
        preview_id = secrets.token_urlsafe(9)
        while preview_id in _store.previews:
            preview_id = secrets.token_urlsafe(9)
        result = Preview(
            preview_id=preview_id,
            teacher_id=teacher.pk,
            activity_id=activity.pk,
            spreadsheet_id=activity.spreadsheet_id,
            sheet_id=activity.sheet_id,
            source_url=activity.source_url,
            spreadsheet_title=sheet.spreadsheet_title,
            sheet_title=sheet.sheet.title,
            created_at=now,
            results=_result_keys(outcomes),
            items=items,
            skipped=_skipped(outcomes),
        )
        _store.previews[preview_id] = result
    return result


# ---------------------------------------------------------------- 確認（D5）


@dataclass
class _Plan:
    updates: list[tuple[str, str]] = field(default_factory=list)
    titles: list[str] = field(default_factory=list)  # updates[i] 所屬題號（給受保護範圍的訊息）
    questions: set[int] = field(default_factory=set)
    overwritten: int = 0
    skipped: Counter = field(default_factory=Counter)


def _validate(p: Preview, mode, fallback_keys) -> tuple[str | None, set[str]]:
    if mode in (None, ""):
        mode = None
    elif mode not in (OVERWRITE_ALL, SKIP_NON_EMPTY):
        raise WritebackError("INVALID_MODE", keep_preview=True)
    keys = list(fallback_keys or [])
    tickable = {i.key for i in p.items if i.tickable}
    if len(keys) > MAX_FALLBACKS or len(set(keys)) != len(keys) or not set(keys) <= tickable:
        raise WritebackError("INVALID_FALLBACK", keep_preview=True)
    selected = set(keys)
    needs_mode = p.has_overwrite or any(i.fallback_overwrites for i in p.items if i.key in selected)
    if needs_mode and mode is None:
        raise WritebackError("OVERWRITE_REQUIRED", keep_preview=True)
    return mode, selected


def _plan(p: Preview, mode: str | None, selected: set[str]) -> _Plan:
    plan = _Plan()
    for item in p.items:
        if item.status == DUPLICATED:
            plan.skipped[DUPLICATED] += 1
            continue
        cell, status = item.cell, item.status
        if status == MISSING:
            if item.key not in selected:
                plan.skipped[MISSING] += 1
                continue
            cell, status = item.fallback_cell, content_status(item.current, item.answer)
        if status == SAME:
            continue
        if status == OVERWRITE and mode != OVERWRITE_ALL:
            plan.skipped[NON_EMPTY] += 1
            continue
        plan.updates.append((cell, item.answer))  # 只寫答案原文：不去除空白、不加組名
        plan.titles.append(item.question_label)
        plan.questions.add(item.question_id)
        if status == OVERWRITE:
            plan.overwritten += 1
    return plan


def _recheck(teacher, p: Preview, activity: Activity) -> SheetData:
    """重新讀取並比對預覽（answer-writeback「確認寫回前重新比對」）；不同就丟出 STALE。"""
    sheet = _read(teacher, activity, confirming=True)
    outcomes = reader.outcomes(activity)
    fresh_results = _result_keys(outcomes)
    if fresh_results != p.results:
        position = {o.question_id: o.position for o in outcomes}
        changed_ids = sorted(
            (qid for qid in set(p.results) | set(fresh_results)
             if p.results.get(qid, (None, None))[1] != fresh_results.get(qid, (None, None))[1]),
            key=lambda qid: position.get(qid, 0),
        )
        titles = "、".join((fresh_results.get(qid) or p.results[qid])[0] for qid in changed_ids)
        raise WritebackError("STALE", message=f"搶答結果在預覽後有變動（{titles}），請重新預覽", retry_preview=True)
    fresh = {i.key: i for i in resolve_items(outcomes, sheet)}
    changed = []
    for item in p.items:
        now = fresh.get(item.key)
        if (now is None or now.compare_key() != item.compare_key()) and item.question_title not in changed:
            changed.append(item.question_title)
    if changed:
        where = "、".join(f"{t}作答格" for t in changed)
        raise WritebackError("STALE", message=f"學習單在預覽後有變動（{where}），請重新預覽", retry_preview=True)
    return sheet


def confirm(teacher, preview_id: str, mode, fallback_keys) -> Outcome:
    # ---- 臨界區：在鎖內完成檢查並設定 WRITING，之後才呼叫 Google（D4） ----
    with _store.lock:
        _store.purge(clock.now())
        p = _store.previews.get(preview_id) if PREVIEW_ID_RE.match(preview_id or "") else None
        if p is None or p.teacher_id != teacher.pk:
            raise WritebackError("PREVIEW_EXPIRED", retry_preview=True)
        if p.state == DONE and p.outcome is not None:
            return p.outcome
        if p.state == WRITING or _store.writing:
            raise WritebackError("IN_PROGRESS", keep_preview=True)
        mode, selected = _validate(p, mode, fallback_keys)
        p.state = WRITING
        _store.writing = True
        store = _store

    try:
        activity = Activity.objects.get(pk=p.activity_id)
        sheet = _recheck(teacher, p, activity)
        plan = _plan(p, mode, selected)
        locked = []
        for (cell, _value), label in zip(plan.updates, plan.titles):
            if sheet.grid.is_protected(cell) and label not in locked:
                locked.append(label)
        if locked:
            raise WritebackError(
                "SHEET_PROTECTED_RANGE",
                message=f"第 {'、'.join(locked)} 題作答格位於受保護範圍，無法寫入",
                keep_preview=True,
            )
        if plan.updates:
            try:
                SheetsService().write_cells(teacher, p.spreadsheet_id, p.sheet_id, plan.updates)
            except SheetsError as err:
                raise from_sheets_error(
                    err, spreadsheet_title=activity.spreadsheet_title, sheet_title=activity.sheet_title, confirming=True
                ) from None
        outcome = Outcome(
            written_cells=len(plan.updates),
            written_questions=len(plan.questions),
            overwritten=plan.overwritten,
            skipped=[(r, plan.skipped[r]) for r in (NON_EMPTY, MISSING, DUPLICATED) if plan.skipped[r]],
            url=p.source_url,
        )
    except WritebackError as exc:
        with store.lock:
            if exc.code == "STALE":
                store.previews.pop(p.preview_id, None)  # 只能重新預覽
            else:
                p.state = READY  # 可在同一份預覽上重試
            store.writing = False
        _record(teacher, p, ExportEvent.Type.WRITEBACK_FAILED, failure_code=exc.code)
        logger.warning("寫回失敗：activity=%s code=%s", p.activity_id, exc.code)
        raise
    except Exception:
        with store.lock:
            p.state = READY
            store.writing = False
        _record(teacher, p, ExportEvent.Type.WRITEBACK_FAILED, failure_code="INTERNAL_ERROR")
        raise

    with store.lock:
        p.state = DONE
        p.outcome = outcome
        store.writing = False
    _record(teacher, p, ExportEvent.Type.WRITEBACK_SUCCEEDED, outcome=outcome)
    logger.info(
        "寫回完成：activity=%s written=%s overwritten=%s skipped=%s",
        p.activity_id, outcome.written_cells, outcome.overwritten, outcome.skipped_cells,
    )
    return outcome


def _record(teacher, p: Preview, type_, *, outcome: Outcome | None = None, failure_code: str | None = None):
    ExportEvent.objects.create(
        at=clock.now(),
        actor=teacher,
        activity_id=p.activity_id,
        type=type_,
        spreadsheet_id=p.spreadsheet_id,
        written=outcome.written_cells if outcome else 0,
        overwritten=outcome.overwritten if outcome else 0,
        skipped=outcome.skipped_cells if outcome else 0,
        failure_code=failure_code,
    )
