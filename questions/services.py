"""題目匯入流程（question-import、question-set spec；design D10、D11、D14、D15）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from core.errors import UserErrorException
from google_sheets import codec
from google_sheets.grid import GridSnapshot, display_cell
from google_sheets.links import parse_sheet_link, spreadsheet_url
from google_sheets.services import SheetsService

from . import annotation
from .errors import QuestionError
from .locks import question_set_lock_error
from .models import AnswerSlot, ImportDraft, QuestionEvent, QuestionSet, QuestionSetQuestion

DRAFT_TTL = timedelta(minutes=30)


# ---------------------------------------------------------------- 共用


def record_event(actor, type_, *, spreadsheet_id=None, sheet_title=None, question_count=None):
    QuestionEvent.objects.create(
        at=timezone.now(),
        actor=actor,
        type=type_,
        spreadsheet_id=spreadsheet_id,
        sheet_title=sheet_title,
        question_count=question_count,
    )


def ensure_unlocked():
    error = question_set_lock_error()
    if error is not None:
        raise UserErrorException(error, status=409)


def current_set() -> QuestionSet | None:
    return QuestionSet.objects.first()


def snapshot_of(draft: ImportDraft) -> GridSnapshot:
    return GridSnapshot.from_json(draft.snapshot_json)


def purge_drafts():
    """刪除已過期的未完成草稿，以及不再需要的已確認草稿（只保留目前題目集的來源草稿）。"""
    now = timezone.now()
    ImportDraft.objects.filter(status=ImportDraft.Status.OPEN, expires_at__lt=now).delete()
    keep = current_set()
    confirmed = ImportDraft.objects.filter(status=ImportDraft.Status.CONFIRMED)
    if keep is not None:
        confirmed = confirmed.exclude(pk=keep.draft_id)
    confirmed.delete()


def current_draft(user) -> ImportDraft | None:
    return ImportDraft.objects.filter(
        user=user, status=ImportDraft.Status.OPEN, expires_at__gt=timezone.now()
    ).first()


# ---------------------------------------------------------------- 讀取學習單（建立草稿）


def _create_draft(user, *, spreadsheet_id, sheet_id, source_url, origin) -> ImportDraft:
    data = SheetsService().read_sheet(user, spreadsheet_id, sheet_id)
    doc, restore_warnings = codec.decode(data.metadata, data.grid)
    doc = annotation.prepare(doc, data.grid)
    now = timezone.now()
    with transaction.atomic():
        purge_drafts()
        ImportDraft.objects.filter(user=user, status=ImportDraft.Status.OPEN).delete()
        return ImportDraft.objects.create(
            user=user,
            origin=origin,
            spreadsheet_id=data.spreadsheet_id,
            spreadsheet_title=data.spreadsheet_title,
            sheet_id=data.sheet.sheet_id,
            sheet_title=data.sheet.title,
            source_url=source_url,
            sheets_json=[{"sheetId": s.sheet_id, "title": s.title} for s in data.sheets],
            snapshot_json=data.grid.to_json(),
            annotations_json=doc,
            metadata_fingerprint=codec.fingerprint(data.metadata),
            restored_count=len(doc["questions"]),
            restore_warnings_json=restore_warnings,
            revision=0,
            created_at=now,
            updated_at=now,
            expires_at=now + DRAFT_TTL,
        )


def read_sheet_link(user, link_text: str, sheet_id: int | None = None) -> ImportDraft:
    """讀取學習單並建立標註草稿（question-import spec「讀取學習單並開始標註」）。

    連結在連線 Google 之前先驗證；老師另外選擇的分頁優先於連結中的 gid。
    """
    link = parse_sheet_link(link_text)
    return _create_draft(
        user,
        spreadsheet_id=link.spreadsheet_id,
        sheet_id=sheet_id if sheet_id is not None else link.gid,
        source_url=link_text.strip(),
        origin=ImportDraft.Origin.IMPORT,
    )


def reimport(user) -> ImportDraft:
    """重新讀取目前題目集的來源（以分頁 ID 識別）並帶回標註（question-set spec「重新匯入」）。"""
    ensure_unlocked()
    qs = current_set()
    if qs is None:
        raise QuestionError("NO_QUESTION_SET")
    return _create_draft(
        user,
        spreadsheet_id=qs.spreadsheet_id,
        sheet_id=qs.sheet_id,
        source_url=qs.source_url or spreadsheet_url(qs.spreadsheet_id, qs.sheet_id),
        origin=ImportDraft.Origin.REIMPORT,
    )


# ---------------------------------------------------------------- 自動儲存標註


def _open_draft(user, draft_id) -> ImportDraft:
    draft = ImportDraft.objects.filter(pk=draft_id, user=user).first()
    if draft is None:
        raise QuestionError("DRAFT_NOT_FOUND")
    if draft.status == ImportDraft.Status.OPEN and draft.expires_at <= timezone.now():
        raise QuestionError("DRAFT_EXPIRED")
    return draft


def save_annotations(user, draft_id, revision, raw) -> dict:
    """保存整份標註文件（design D10）：形狀檢查 → 正規化 → 自動編號 → revision 條件式更新 → 延長 30 分鐘。"""
    draft = _open_draft(user, draft_id)
    if draft.status != ImportDraft.Status.OPEN:
        raise QuestionError("DRAFT_NOT_FOUND")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        raise QuestionError("ANNOTATION_FORMAT")
    try:
        doc = annotation.clean_document(raw)
    except annotation.AnnotationFormatError as exc:
        raise QuestionError("ANNOTATION_FORMAT", message=str(exc)) from None
    snapshot = snapshot_of(draft)
    if any(not snapshot.contains(c) for c in annotation.annotated_cells(doc)):
        raise QuestionError("ANNOTATION_FORMAT", message="格子不在學習單範圍內")
    doc = annotation.prepare(doc, snapshot)
    now = timezone.now()
    updated = ImportDraft.objects.filter(
        pk=draft.pk, status=ImportDraft.Status.OPEN, revision=revision, expires_at__gt=now
    ).update(annotations_json=doc, revision=revision + 1, updated_at=now, expires_at=now + DRAFT_TTL)
    if not updated:
        raise QuestionError("DRAFT_REVISION_CONFLICT", details={"revision": draft.revision})
    return {
        "revision": revision + 1,
        "annotations": doc,
        # 編輯器的錯誤清單與題號總覽的「⚠」以「會阻擋預覽的問題」為準（question-annotation spec「題號總覽」）
        "validation": annotation.validate(doc, snapshot, complete=True),
        "expiresAt": (now + DRAFT_TTL).isoformat(),
    }


# ---------------------------------------------------------------- 預覽


def build_view(doc: dict, snapshot: GridSnapshot, sheet_title: str) -> list[dict]:
    """題目清單（預覽用）：題號、類型、共同題幹、各小題的文字與位置。"""
    out = []
    for q in doc["questions"]:
        stem = None
        if q["stemCell"]:
            stem = {"text": snapshot.cell_at(q["stemCell"])[0], "cell": display_cell(sheet_title, q["stemCell"])}
        parts = []
        for i, p in enumerate(q["parts"]):
            text, error = snapshot.cell_at(p["answerCell"]) if p["answerCell"] else ("", False)
            parts.append(
                {
                    "part_label": codec.part_label(i) if q["kind"] == "GROUP" else None,
                    "text": snapshot.cell_at(p["questionCell"])[0] if p["questionCell"] else "",
                    "question_cell": display_cell(sheet_title, p["questionCell"] or ""),
                    "answer_cell": display_cell(sheet_title, p["answerCell"] or ""),
                    "answer_has_content": bool(text or error),
                }
            )
        out.append({"label": q["label"].strip(), "kind": q["kind"], "stem": stem, "parts": parts})
    return out


@dataclass
class Preview:
    draft: ImportDraft
    questions: list[dict]
    question_count: int
    slot_count: int
    warnings: list[dict]
    replaces: QuestionSet | None


def preview(user, draft_id) -> Preview:
    """預覽匯入（question-import spec「預覽匯入」）。有未完成或不合規的項目時丟出 ANNOTATION_INVALID。"""
    draft = _open_draft(user, draft_id)
    if draft.status != ImportDraft.Status.OPEN:
        raise QuestionError("DRAFT_NOT_FOUND")
    snapshot = snapshot_of(draft)
    doc = draft.annotations_json
    result = annotation.validate(doc, snapshot, complete=True)
    if result["issues"]:
        raise QuestionError("ANNOTATION_INVALID", details=result)
    return Preview(
        draft=draft,
        questions=build_view(doc, snapshot, draft.sheet_title),
        question_count=len(doc["questions"]),
        slot_count=annotation.slot_count(doc),
        warnings=result["warnings"],
        replaces=current_set(),
    )


# ---------------------------------------------------------------- 確認匯入


@dataclass
class ConfirmResult:
    question_set: QuestionSet
    already: bool = False


def _sheet_changed(draft: ImportDraft, snapshot: GridSnapshot, doc: dict, fresh) -> bool:
    """確認前比對：使用範圍、合併範圍、被標註格子的內容、本系統既有標註（design D11）。"""
    grid = fresh.grid
    if (grid.row_count, grid.column_count) != (snapshot.row_count, snapshot.column_count):
        return True
    if sorted(grid.merges) != sorted(snapshot.merges):
        return True
    if any(grid.cell_at(c) != snapshot.cell_at(c) for c in annotation.annotated_cells(doc)):
        return True
    return codec.fingerprint(fresh.metadata) != draft.metadata_fingerprint


def _save_question_set(user, draft: ImportDraft, doc: dict, snapshot: GridSnapshot) -> QuestionSet:
    now = timezone.now()
    QuestionSet.objects.all().delete()
    qs = QuestionSet.objects.create(
        spreadsheet_id=draft.spreadsheet_id,
        spreadsheet_title=draft.spreadsheet_title,
        sheet_id=draft.sheet_id,
        sheet_title=draft.sheet_title,
        source_url=draft.source_url,
        question_count=len(doc["questions"]),
        slot_count=annotation.slot_count(doc),
        imported_at=now,
        imported_by=user,
        draft_id=draft.id,
    )
    for position, q in enumerate(doc["questions"], start=1):
        question = QuestionSetQuestion.objects.create(
            question_set=qs,
            position=position,
            question_key=q["key"],
            label=q["label"].strip(),
            kind=q["kind"],
            stem_text=snapshot.cell_at(q["stemCell"])[0] if q["stemCell"] else None,
            stem_cell=q["stemCell"],
        )
        AnswerSlot.objects.bulk_create(
            AnswerSlot(
                question=question,
                part_index=i,
                part_label=codec.part_label(i) if q["kind"] == "GROUP" else None,
                question_text=snapshot.cell_at(p["questionCell"])[0],
                question_cell=p["questionCell"],
                answer_cell=p["answerCell"],
                answer_had_content=any(snapshot.cell_at(p["answerCell"])),
            )
            for i, p in enumerate(q["parts"])
        )
    return qs


def confirm(user, draft_id) -> ConfirmResult:
    """確認匯入（question-import spec「確認匯入」）。重複送出只套用一次。"""
    draft = ImportDraft.objects.filter(pk=draft_id, user=user).first()
    if draft is None:
        raise QuestionError("DRAFT_NOT_FOUND")
    if draft.status == ImportDraft.Status.CONFIRMED:
        qs = current_set()
        if qs is not None and qs.draft_id == draft.id:
            return ConfirmResult(qs, already=True)
        raise QuestionError("DRAFT_NOT_FOUND")
    if draft.status == ImportDraft.Status.CONFIRMING:
        raise QuestionError("IMPORT_IN_PROGRESS")
    if draft.expires_at <= timezone.now():
        raise QuestionError("DRAFT_EXPIRED")
    ensure_unlocked()

    # 搶到確認權：只有一個請求能把 OPEN 改成 CONFIRMING
    claimed = ImportDraft.objects.filter(pk=draft.pk, status=ImportDraft.Status.OPEN).update(
        status=ImportDraft.Status.CONFIRMING
    )
    if not claimed:
        return confirm(user, draft_id)
    try:
        snapshot = snapshot_of(draft)
        doc = draft.annotations_json
        result = annotation.validate(doc, snapshot, complete=True)
        if result["issues"]:
            raise QuestionError("ANNOTATION_INVALID", details=result)
        sheets = SheetsService()
        fresh = sheets.read_sheet(user, draft.spreadsheet_id, draft.sheet_id)
        if _sheet_changed(draft, snapshot, doc, fresh):
            raise QuestionError("SHEET_CHANGED")
        sheets.replace_annotations(user, draft.spreadsheet_id, draft.sheet_id, codec.encode(doc, draft.sheet_id))
        with transaction.atomic():
            # 呼叫 Google 的數秒間可能有人開始活動：在取代題目集的交易內再檢查一次（buzzer-activity-core design D11）
            ensure_unlocked()
            qs = _save_question_set(user, draft, doc, snapshot)
            ImportDraft.objects.filter(pk=draft.pk).update(
                status=ImportDraft.Status.CONFIRMED,
                snapshot_json={},
                annotations_json={},
                sheets_json=[],
                restore_warnings_json=[],
                updated_at=timezone.now(),
            )
            record_event(
                user,
                QuestionEvent.Type.REIMPORTED
                if draft.origin == ImportDraft.Origin.REIMPORT
                else QuestionEvent.Type.IMPORTED,
                spreadsheet_id=qs.spreadsheet_id,
                sheet_title=qs.sheet_title,
                question_count=qs.question_count,
            )
        return ConfirmResult(qs)
    except Exception:
        ImportDraft.objects.filter(pk=draft.pk, status=ImportDraft.Status.CONFIRMING).update(
            status=ImportDraft.Status.OPEN
        )
        raise


# ---------------------------------------------------------------- 清除題目集


def clear_question_set(user) -> bool:
    """清除題目集（question-set spec「清除題目集」）；試算表上的標註保留。"""
    ensure_unlocked()
    with transaction.atomic():
        ensure_unlocked()  # 與開始活動互相序列化（buzzer-activity-core design D11）
        qs = current_set()
        if qs is None:
            return False
        info = (qs.spreadsheet_id, qs.sheet_title, qs.question_count)
        qs.delete()
        record_event(
            user, QuestionEvent.Type.CLEARED, spreadsheet_id=info[0], sheet_title=info[1], question_count=info[2]
        )
    return True


# ---------------------------------------------------------------- 目前題目集的呈現


def question_set_view(qs: QuestionSet) -> list[dict]:
    out = []
    for q in qs.questions.prefetch_related("slots"):
        out.append(
            {
                "label": q.label,
                "kind": q.kind,
                "stem": {"text": q.stem_text, "cell": display_cell(qs.sheet_title, q.stem_cell)} if q.stem_cell else None,
                "parts": [
                    {
                        "part_label": s.part_label,
                        "text": s.question_text,
                        "question_cell": display_cell(qs.sheet_title, s.question_cell),
                        "answer_cell": display_cell(qs.sheet_title, s.answer_cell),
                        "answer_has_content": s.answer_had_content,
                    }
                    for s in q.slots.all()
                ],
            }
        )
    return out
