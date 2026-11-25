"""標註規則（design D8；照 SpecKit `shared/src/annotation.ts` 移植，問題代碼與訊息文字相同）。

規則只有這一份實作：編輯器每次自動儲存後，伺服器回傳正規化後的標註與驗證結果。
標註文件為 dict：{"questions":[{"key","label","labelManual","kind","stemCell","parts":[{"questionCell","answerCell"}]}]}
"""

from __future__ import annotations

from google_sheets.codec import MAX_PARTS, MAX_QUESTIONS, QUESTION_KEY_RE, part_label
from google_sheets.grid import GridSnapshot, is_valid_cell_ref

MAX_QUESTION_TEXT = 2000
MAX_LABEL_LENGTH = 20
MAX_ISSUES = 50
# 題號在保存時的硬上限（超過 20 字是驗證問題，不是格式錯誤；這裡只防止過大的請求）
MAX_RAW_LABEL = 200

ROLE_TEXT = {"question": "題目格", "answer": "作答格", "stem": "共同題幹"}


class AnnotationFormatError(ValueError):
    """標註文件的形狀不對（型別、格式、上限）：不保存，回 400。"""


# ---------------------------------------------------------------- 形狀檢查


def _cell_or_none(value):
    if value is None:
        return None
    if not is_valid_cell_ref(value):
        raise AnnotationFormatError("格子位置格式不正確")
    return value


def clean_document(raw) -> dict:
    """檢查 JSON 形狀並回傳只含已知欄位的新文件。格式錯誤或超過上限時丟出 AnnotationFormatError。"""
    if not isinstance(raw, dict) or not isinstance(raw.get("questions"), list):
        raise AnnotationFormatError("標註格式不正確")
    questions = raw["questions"]
    if len(questions) > MAX_QUESTIONS:
        raise AnnotationFormatError(f"題目數已達上限 {MAX_QUESTIONS} 題")
    seen = set()
    out = []
    for q in questions:
        if not isinstance(q, dict):
            raise AnnotationFormatError("標註格式不正確")
        key = q.get("key")
        if not isinstance(key, str) or not QUESTION_KEY_RE.match(key) or key in seen:
            raise AnnotationFormatError("題目識別格式不正確")
        seen.add(key)
        label = q.get("label")
        if not isinstance(label, str) or len(label) > MAX_RAW_LABEL:
            raise AnnotationFormatError("題號格式不正確")
        if q.get("kind") not in ("SINGLE", "GROUP") or not isinstance(q.get("labelManual"), bool):
            raise AnnotationFormatError("標註格式不正確")
        parts = q.get("parts")
        if not isinstance(parts, list) or len(parts) > MAX_PARTS:
            raise AnnotationFormatError(f"每題最多 {MAX_PARTS} 個小題")
        clean_parts = []
        for p in parts:
            if not isinstance(p, dict):
                raise AnnotationFormatError("標註格式不正確")
            clean_parts.append(
                {"questionCell": _cell_or_none(p.get("questionCell")), "answerCell": _cell_or_none(p.get("answerCell"))}
            )
        out.append(
            {
                "key": key,
                "label": label,
                "labelManual": q["labelManual"],
                "kind": q["kind"],
                "stemCell": _cell_or_none(q.get("stemCell")),
                "parts": clean_parts,
            }
        )
    return {"questions": out}


# ---------------------------------------------------------------- 正規化與自動編號


def normalize(doc: dict, snapshot: GridSnapshot) -> dict:
    """所有格子正規化為合併範圍左上角（question-annotation spec「合併格與位置表示」）。"""

    def n(ref):
        return snapshot.normalize(ref) if ref is not None and is_valid_cell_ref(ref) else ref

    return {
        "questions": [
            {
                **q,
                "stemCell": n(q["stemCell"]),
                "parts": [{"questionCell": n(p["questionCell"]), "answerCell": n(p["answerCell"])} for p in q["parts"]],
            }
            for q in doc["questions"]
        ]
    }


def auto_number(doc: dict) -> dict:
    """未經手動修改的題號依目前順序編為 1、2、3…（question-annotation spec「題號與順序」）。"""
    return {
        "questions": [q if q["labelManual"] else {**q, "label": str(i + 1)} for i, q in enumerate(doc["questions"])]
    }


def prepare(doc: dict, snapshot: GridSnapshot) -> dict:
    return auto_number(normalize(doc, snapshot))


# ---------------------------------------------------------------- 驗證


def question_title(q: dict, index: int, part_index: int | None = None) -> str:
    label = q["label"].strip() or str(index + 1)
    base = f"第 {label} 題"
    return base + part_label(part_index) if q["kind"] == "GROUP" and part_index is not None else base


def _issue(code, message, hint, **at) -> dict:
    return {"code": code, **at, "message": message, "hint": hint}


def validate(doc: dict, snapshot: GridSnapshot, *, complete: bool) -> dict:
    """回傳 {"issues", "warnings", "totalIssues"}。issues 阻擋預覽與匯入，warnings 只提醒。

    `complete=True`（預覽與確認匯入）時，未完成的題目也視為問題；issues 最多回傳 50 項。
    """
    issues: list[dict] = []
    warnings: list[dict] = []
    owners: dict[str, tuple[str, str]] = {}
    labels: set[str] = set()

    if len(doc["questions"]) > MAX_QUESTIONS:
        issues.append(
            _issue(
                "TOO_MANY_QUESTIONS",
                f"題目數為 {len(doc['questions'])} 題，超過上限 {MAX_QUESTIONS} 題",
                "請刪除多餘的題目",
            )
        )
    if complete and not doc["questions"]:
        issues.append(_issue("NO_QUESTIONS", "尚未標註任何題目", "請按「新增題目」開始標註"))

    def check_cell(ref, role: str, q: dict, qi: int, pi: int | None):
        title = question_title(q, qi, pi)
        at = {"questionKey": q["key"]}
        if pi is not None:
            at["partIndex"] = pi
        if not snapshot.contains(ref):
            issues.append(_issue("CELL_OUT_OF_RANGE", f"{title}的{ROLE_TEXT[role]}不在學習單範圍內", "請重新點選格子", **at))
            return None
        cell = snapshot.normalize(ref)
        owner = owners.get(cell)
        if owner:
            issues.append(
                _issue(
                    "CELL_ROLE_CONFLICT",
                    f"{cell} 已是{owner[0]}的{ROLE_TEXT[owner[1]]}，請先移除原本的標註",
                    "每個格子只能擔任一個角色",
                    cell=cell,
                    **at,
                )
            )
            return None
        owners[cell] = (title, role)
        if snapshot.is_hidden(cell):
            warnings.append(
                _issue(
                    "CELL_HIDDEN",
                    f"{title}的{ROLE_TEXT[role]} {cell} 位於隱藏的列或欄",
                    "確認這是要使用的格子",
                    cell=cell,
                    **at,
                )
            )
        text, error = snapshot.cell_at(cell)
        if role == "answer":
            if text or error:
                warnings.append(
                    _issue(
                        "ANSWER_HAS_CONTENT",
                        f"{title}的作答格 {cell} 已有內容",
                        "系統不會保存這個內容；日後寫回答案時會再確認是否覆寫",
                        cell=cell,
                        **at,
                    )
                )
            return cell
        if error:
            issues.append(
                _issue(
                    "QUESTION_TEXT_ERROR_VALUE",
                    f"{cell} 的內容是公式錯誤值（{text}）",
                    "請修正試算表中的公式，或點選其他格子",
                    cell=cell,
                    **at,
                )
            )
        elif not text.strip():
            issues.append(
                _issue(
                    "QUESTION_TEXT_EMPTY",
                    f"{cell} 沒有文字，{ROLE_TEXT[role]}必須有內容",
                    "請點選有題目文字的格子",
                    cell=cell,
                    **at,
                )
            )
        elif len(text) > MAX_QUESTION_TEXT:
            issues.append(
                _issue(
                    "QUESTION_TEXT_TOO_LONG",
                    f"{cell} 的文字有 {len(text)} 字，超過上限 {MAX_QUESTION_TEXT} 字",
                    "請縮短題目文字",
                    cell=cell,
                    **at,
                )
            )
        return cell

    for qi, q in enumerate(doc["questions"]):
        title = question_title(q, qi)
        label = q["label"].strip()
        if not label or len(label) > MAX_LABEL_LENGTH:
            issues.append(
                _issue("LABEL_INVALID", f"{title}的題號須為 1–{MAX_LABEL_LENGTH} 個字", "請修改題號", questionKey=q["key"])
            )
        elif label in labels:
            issues.append(_issue("LABEL_DUPLICATE", f"題號「{label}」重複", "每一題的題號必須不同", questionKey=q["key"]))
        else:
            labels.add(label)

        if q["kind"] == "SINGLE" and (len(q["parts"]) != 1 or q["stemCell"] is not None):
            issues.append(
                _issue(
                    "SINGLE_SHAPE_INVALID",
                    f"{title}是單題，只能有一個題目格與一個作答格",
                    "若有多個小題，請改為題組",
                    questionKey=q["key"],
                )
            )
        if q["kind"] == "GROUP":
            if len(q["parts"]) > MAX_PARTS:
                issues.append(
                    _issue(
                        "TOO_MANY_PARTS",
                        f"{title}有 {len(q['parts'])} 個小題，超過上限 {MAX_PARTS} 個",
                        "請刪除多餘的小題",
                        questionKey=q["key"],
                    )
                )
            elif not q["parts"] and complete:
                issues.append(
                    _issue(
                        "GROUP_WITHOUT_PARTS",
                        f"{title}是題組，但還沒有任何小題",
                        "請新增小題，或刪除這一題",
                        questionKey=q["key"],
                    )
                )
            elif len(q["parts"]) == 1:
                warnings.append(
                    _issue("GROUP_SINGLE_PART", f"{title}是題組但只有一個小題", "可改為單題", questionKey=q["key"])
                )
            if q["stemCell"] is not None:
                check_cell(q["stemCell"], "stem", q, qi, None)

        for pi, p in enumerate(q["parts"]):
            part_index = pi if q["kind"] == "GROUP" else None
            part_title = question_title(q, qi, part_index)
            at = {"questionKey": q["key"]}
            if part_index is not None:
                at["partIndex"] = part_index
            q_cell = snapshot.normalize(p["questionCell"]) if p["questionCell"] else None
            a_cell = snapshot.normalize(p["answerCell"]) if p["answerCell"] else None
            if q_cell and a_cell and q_cell == a_cell:
                issues.append(
                    _issue(
                        "SAME_CELL_QA",
                        f"{part_title}的題目格與作答格不能是同一格（{q_cell}）",
                        "請重新點選作答格",
                        cell=q_cell,
                        **at,
                    )
                )
                check_cell(p["questionCell"], "question", q, qi, part_index)
                continue
            if p["answerCell"] is None and complete:
                issues.append(_issue("MISSING_ANSWER_CELL", f"{part_title}缺少作答格", "請點選該題的作答格", **at))
            if p["questionCell"] is None:
                if complete:
                    issues.append(_issue("MISSING_QUESTION_CELL", f"{part_title}缺少題目格", "請點選該題的題目格", **at))
            else:
                check_cell(p["questionCell"], "question", q, qi, part_index)
            if p["answerCell"] is not None:
                check_cell(p["answerCell"], "answer", q, qi, part_index)

    return {"issues": issues[:MAX_ISSUES], "warnings": warnings, "totalIssues": len(issues)}


def annotated_cells(doc: dict) -> list[str]:
    """所有被標註的格子（確認匯入前比對內容用）。"""
    cells = []
    for q in doc["questions"]:
        if q["stemCell"]:
            cells.append(q["stemCell"])
        for p in q["parts"]:
            cells += [c for c in (p["questionCell"], p["answerCell"]) if c]
    return cells


def slot_count(doc: dict) -> int:
    return sum(len(q["parts"]) for q in doc["questions"])
