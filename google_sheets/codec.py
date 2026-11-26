"""老師的標註 ⇄ 試算表上的 developer metadata（design D7、D12；SpecKit `annotationCodec.ts`）。

Developer metadata 只能附在整列、整欄或分頁上，所以一格＝「列錨點（qimport.row）× 欄錨點
（qimport.col）」，題目順序與題號存在分頁層級（qimport.set）。格式與 SpecKit 完全相同：

- qimport.set（分頁）：{"v":1,"qs":[{"q":key,"n":題號,"m":0|1,"k":"S"|"G","np":小題數,"s":0|1}]}
- qimport.row（列）：[{"c":欄錨點,"q":key,"p":小題序（共同題幹 -1）,"r":"Q"|"A"|"S"}]
- qimport.col（欄）：{"c":欄錨點}

標註文件（AnnotationDocument）是與 SpecKit 相同形狀的 dict：
{"questions":[{"key","label","labelManual","kind","stemCell","parts":[{"questionCell","answerCell"}]}]}
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections import defaultdict
from dataclasses import dataclass

from .gateway import MetadataEntry
from .grid import GridSnapshot, parse_cell_ref, to_cell_ref

SET_KEY, ROW_KEY, COL_KEY = "qimport.set", "qimport.row", "qimport.col"
QUESTION_KEY_RE = re.compile(r"^[a-z0-9]{4,12}$")
MAX_QUESTIONS = 200
MAX_PARTS = 10
_ANCHOR_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"
ROLE_TEXT = {"Q": "題目格", "A": "作答格", "S": "共同題幹"}

# 依標註定位作答格的三種結果（google-sheets-integration spec「依標註定位作答格」）
FOUND = "FOUND"  # 找到：恰好一格，且該格沒有其他標註
NOT_FOUND = "NOT_FOUND"  # 找不到：沒有這個作答格的標註（列或欄已刪除、標註被移除或已被新的匯入取代）
DUPLICATED = "DUPLICATED"  # 重複：同一作答格的標註在兩格以上，或該格同時有其他標註


@dataclass(frozen=True)
class SlotLocation:
    question_key: str
    part_index: int
    status: str  # FOUND | NOT_FOUND | DUPLICATED
    cell: str | None  # A1，只有 FOUND 時有值


def part_label(index: int) -> str:
    return f"（{index + 1}）"


def _new_anchor(used: set[str]) -> str:
    while True:
        anchor = "".join(secrets.choice(_ANCHOR_CHARS) for _ in range(6))
        if anchor not in used:
            used.add(anchor)
            return anchor


# ---------------------------------------------------------------- encode


def encode(doc: dict, sheet_id: int) -> list[MetadataEntry]:
    """把完整的標註文件編成要寫入試算表的 metadata（每次重新產生欄錨點）。"""
    used: set[str] = set()
    col_anchor: dict[int, str] = {}
    rows: dict[int, list[dict]] = defaultdict(list)

    def place(cell, q: str, p: int, r: str):
        pos = parse_cell_ref(cell) if cell else None
        if not pos:
            return
        row, col = pos
        if col not in col_anchor:
            col_anchor[col] = _new_anchor(used)
        rows[row].append({"c": col_anchor[col], "q": q, "p": p, "r": r})

    qs = []
    for question in doc["questions"]:
        qs.append(
            {
                "q": question["key"],
                "n": question["label"],
                "m": 1 if question["labelManual"] else 0,
                "k": "G" if question["kind"] == "GROUP" else "S",
                "np": len(question["parts"]),
                "s": 1 if question["stemCell"] else 0,
            }
        )
        place(question["stemCell"], question["key"], -1, "S")
        for p, part in enumerate(question["parts"]):
            place(part["questionCell"], question["key"], p, "Q")
            place(part["answerCell"], question["key"], p, "A")

    dumps = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    entries = [MetadataEntry(SET_KEY, dumps({"v": 1, "qs": qs}), "SHEET", sheet_id)]
    for row, items in rows.items():
        entries.append(MetadataEntry(ROW_KEY, dumps(items), "ROW", sheet_id, row - 1))
    for col, anchor in col_anchor.items():
        entries.append(MetadataEntry(COL_KEY, dumps({"c": anchor}), "COLUMN", sheet_id, col - 1))
    return entries


# ---------------------------------------------------------------- 讀取 metadata


def _anchors(entries: list[MetadataEntry]) -> dict[str, int]:
    """欄錨點 → 目前所在的欄（1 起算）。"""
    anchors = {}
    for e in entries:
        if e.key != COL_KEY or e.location_type != "COLUMN" or e.index is None:
            continue
        try:
            value = json.loads(e.value)
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("c"), str):
            anchors[value["c"]] = e.index + 1
    return anchors


def _placements(entries: list[MetadataEntry]) -> list[tuple[tuple[str, int, str], str]]:
    """所有能對應到格子的標註：[((題目 key, 小題序, 角色), A1)]。欄錨點已不存在的會被略過。"""
    anchors = _anchors(entries)
    out = []
    for e in entries:
        if e.key != ROW_KEY or e.location_type != "ROW" or e.index is None:
            continue
        try:
            items = json.loads(e.value)
        except ValueError:
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            q, p, r, c = item.get("q"), item.get("p"), item.get("r"), item.get("c")
            if not (isinstance(q, str) and isinstance(p, int) and r in ROLE_TEXT and isinstance(c, str)):
                continue
            col = anchors.get(c)
            if col is None:
                continue  # 欄被刪除
            out.append(((q, p, r), to_cell_ref(e.index + 1, col)))
    return out


def annotated_extent(entries: list[MetadataEntry]) -> tuple[int, int]:
    """標註目前所在的最大列與最大欄（1 起算；沒有標註時為 (0, 0)）。

    讀取學習單時用來擴大顯示範圍：空白的作答欄可能在使用範圍之外（例如刪除欄後往左移），
    擴大後帶回的標註才不會因為超出範圍而被丟掉。
    """
    rows = cols = 0
    for _slot, cell in _placements(entries):
        row, col = parse_cell_ref(cell) or (0, 0)
        rows, cols = max(rows, row), max(cols, col)
    return rows, cols


def _set_questions(entries: list[MetadataEntry]) -> list[dict]:
    entry = next((e for e in entries if e.key == SET_KEY), None)
    if entry is None:
        return []
    try:
        value = json.loads(entry.value)
    except ValueError:
        return []
    if not isinstance(value, dict) or not isinstance(value.get("qs"), list):
        return []
    out, seen = [], set()
    for item in value["qs"][:MAX_QUESTIONS]:
        if not isinstance(item, dict):
            continue
        q, n, np_ = item.get("q"), item.get("n"), item.get("np")
        if not (isinstance(q, str) and QUESTION_KEY_RE.match(q) and q not in seen):
            continue
        if not isinstance(n, str) or not isinstance(np_, int) or not 0 <= np_ <= MAX_PARTS:
            continue
        seen.add(q)
        out.append(item)
    return out


# ---------------------------------------------------------------- decode（帶回標註）


def decode(entries: list[MetadataEntry], snapshot: GridSnapshot) -> tuple[dict, list[dict]]:
    """依 metadata 目前所在的列欄還原標註文件（question-import spec「帶回試算表上的標註」）。

    找不到的格子（列或欄被刪除）、兩個標註落在同一格、同一角色出現在兩格時，相關格子設為未指定並回傳提醒。
    """
    set_items = _set_questions(entries)
    if not set_items:
        return {"questions": []}, []

    cells_of: dict[tuple, set[str]] = defaultdict(set)
    owners: dict[str, set[tuple]] = defaultdict(set)
    for slot_id, cell in _placements(entries):
        cells_of[slot_id].add(cell)
        owners[cell].add(slot_id)

    warnings: list[dict] = []
    conflicted: set[tuple] = set()
    for cell, ids in owners.items():
        if len(ids) > 1:
            conflicted |= ids
            warnings.append(
                {
                    "code": "RESTORED_CONFLICT",
                    "cell": cell,
                    "message": f"帶回的標註中有 {len(ids)} 個角色落在同一格 {cell}",
                    "hint": "請重新指定這些格子",
                }
            )

    questions = []
    for qi, item in enumerate(set_items):
        kind = "GROUP" if item.get("k") == "G" else "SINGLE"
        title = f"第 {item['n'] or qi + 1} 題"

        def take(p: int, r: str, _item=item, _kind=kind, _title=title):
            slot_id = (_item["q"], p, r)
            cells = cells_of.get(slot_id, set())
            sub = part_label(p) if p >= 0 and _kind == "GROUP" else ""
            at = {"questionKey": _item["q"]}
            if p >= 0 and _kind == "GROUP":
                at["partIndex"] = p
            if len(cells) == 1 and slot_id not in conflicted:
                cell = next(iter(cells))
                return cell if snapshot.contains(cell) else None
            if not cells:
                warnings.append(
                    {
                        "code": "RESTORED_CELL_MISSING",
                        **at,
                        "message": f"{_title}{sub}的{ROLE_TEXT[r]}已不存在，請重新指定",
                        "hint": "學習單的列或欄可能已被刪除",
                    }
                )
            elif len(cells) > 1:
                warnings.append(
                    {
                        "code": "RESTORED_CONFLICT",
                        **at,
                        "message": f"{_title}{sub}的{ROLE_TEXT[r]}同時出現在 {'、'.join(sorted(cells))}",
                        "hint": "請重新指定這些格子",
                    }
                )
            return None

        questions.append(
            {
                "key": item["q"],
                "label": item["n"],
                "labelManual": item.get("m") == 1,
                "kind": kind,
                "stemCell": take(-1, "S") if item.get("s") == 1 and kind == "GROUP" else None,
                "parts": [
                    {"questionCell": take(p, "Q"), "answerCell": take(p, "A")}
                    # 單題一律恰好一個小題（作答項目）
                    for p in range(item["np"] if kind == "GROUP" else 1)
                ],
            }
        )
    return {"questions": questions}, warnings


# ---------------------------------------------------------------- 定位作答格（給寫回）


def locate(entries: list[MetadataEntry], slots: list[tuple[str, int]]) -> list[SlotLocation]:
    """依標註找出每個作答格目前的位置（design D12）。只看 qimport.row × qimport.col。"""
    cells_of: dict[tuple, set[str]] = defaultdict(set)
    owners: dict[str, set[tuple]] = defaultdict(set)
    for slot_id, cell in _placements(entries):
        cells_of[slot_id].add(cell)
        owners[cell].add(slot_id)
    out = []
    for key, part_index in slots:
        slot_id = (key, part_index, "A")
        cells = cells_of.get(slot_id, set())
        if not cells:
            out.append(SlotLocation(key, part_index, NOT_FOUND, None))
            continue
        cell = next(iter(cells))
        if len(cells) > 1 or owners[cell] != {slot_id}:
            out.append(SlotLocation(key, part_index, DUPLICATED, None))
        else:
            out.append(SlotLocation(key, part_index, FOUND, cell))
    return out


def annotated_cells(entries: list[MetadataEntry]) -> dict[str, list[tuple[str, int, str]]]:
    """本系統每個標註目前所在的格子：{A1: [(題目 key, 小題序, 角色 Q|A|S)]}（給寫回判斷後備位置）。"""
    cells: dict[str, list[tuple[str, int, str]]] = defaultdict(list)
    for slot_id, cell in _placements(entries):
        cells[cell].append(slot_id)
    return dict(cells)


def set_labels(entries: list[MetadataEntry]) -> dict[str, str]:
    """分頁標註（qimport.set）中每個題目 key 的題號。"""
    return {item["q"]: item["n"] for item in _set_questions(entries)}


# ---------------------------------------------------------------- 修改偵測


def fingerprint(entries: list[MetadataEntry]) -> str:
    """本系統 metadata 的穩定雜湊（與順序無關），用來偵測確認前是否被改過（design D11）。"""
    normalized = sorted(
        json.dumps(
            [e.key, e.value, e.location_type, -1 if e.index is None else e.index], ensure_ascii=False
        )
        for e in entries
    )
    return hashlib.sha256("\n".join(normalized).encode("utf-8")).hexdigest()
