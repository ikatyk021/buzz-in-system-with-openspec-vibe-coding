"""A1 表示法與學習單格子快照（SpecKit `shared/src/annotation.ts` 的 A1 工具與 GridSnapshot）。

位置一律是合併範圍的左上角、A1 表示法、不含分頁名稱；畫面上呈現為「分頁名稱!A1」。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_GRID_ROWS = 500
MAX_GRID_COLUMNS = 52
GRID_PADDING = 2

CELL_REF = re.compile(r"^([A-Z]{1,2})([1-9][0-9]{0,2})$")


def col_to_letters(col: int) -> str:
    """1 → A、27 → AA、52 → AZ。"""
    out = ""
    n = col
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def letters_to_col(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def to_cell_ref(row: int, col: int) -> str:
    return f"{col_to_letters(col)}{row}"


def parse_cell_ref(ref) -> tuple[int, int] | None:
    """回傳 (列, 欄)，1 起算；格式不符時為 None。"""
    if not isinstance(ref, str):
        return None
    m = CELL_REF.match(ref)
    if not m:
        return None
    return int(m.group(2)), letters_to_col(m.group(1))


def is_valid_cell_ref(ref) -> bool:
    return parse_cell_ref(ref) is not None


def quote_sheet(title: str) -> str:
    """分頁名稱的 A1 表示法：'名稱'（單引號以 '' 跳脫）。"""
    return "'" + title.replace("'", "''") + "'"


def display_cell(sheet_title: str, ref: str) -> str:
    return f"{sheet_title}!{ref}"


@dataclass(frozen=True)
class GridArea:
    """格子範圍：1 起算、含頭尾；end 為 None 表示延伸到分頁邊界。"""

    start_row: int
    start_col: int
    end_row: int | None
    end_col: int | None

    def contains(self, row: int, col: int) -> bool:
        return (
            self.start_row <= row
            and self.start_col <= col
            and (self.end_row is None or row <= self.end_row)
            and (self.end_col is None or col <= self.end_col)
        )


@dataclass(frozen=True)
class ProtectedArea:
    """目前連結的 Google 帳號不能編輯的受保護範圍與其中允許編輯的例外（sheets-writeback-csv-export D6）。"""

    area: GridArea
    exceptions: tuple[GridArea, ...] = ()

    def covers(self, row: int, col: int) -> bool:
        return self.area.contains(row, col) and not any(e.contains(row, col) for e in self.exceptions)


@dataclass
class GridSnapshot:
    """讀取當下的學習單格子。`cells` 只列非空白格：{A1: (文字, 是否為公式錯誤值)}。

    `protected_areas` 只給寫回使用（寫入前指出受保護的作答格）；題目匯入不使用，也不存入草稿。
    """

    row_count: int
    column_count: int
    cells: dict[str, tuple[str, bool]] = field(default_factory=dict)
    merges: list[tuple[str, str]] = field(default_factory=list)
    hidden_rows: list[int] = field(default_factory=list)
    hidden_columns: list[int] = field(default_factory=list)
    protected_areas: list[ProtectedArea] = field(default_factory=list)

    # ---- 查詢 ----
    def merge_of(self, ref: str) -> tuple[str, str] | None:
        pos = parse_cell_ref(ref)
        if not pos:
            return None
        for start, end in self.merges:
            s, e = parse_cell_ref(start), parse_cell_ref(end)
            if s and e and s[0] <= pos[0] <= e[0] and s[1] <= pos[1] <= e[1]:
                return start, end
        return None

    def normalize(self, ref: str) -> str:
        """合併範圍內任一格正規化為左上角（question-annotation spec「合併格與位置表示」）。"""
        merge = self.merge_of(ref)
        return merge[0] if merge else ref

    def contains(self, ref) -> bool:
        pos = parse_cell_ref(ref)
        return bool(pos) and pos[0] <= self.row_count and pos[1] <= self.column_count

    def cell_at(self, ref: str) -> tuple[str, bool]:
        return self.cells.get(self.normalize(ref), ("", False))

    def is_hidden(self, ref: str) -> bool:
        pos = parse_cell_ref(ref)
        return bool(pos) and (pos[0] in self.hidden_rows or pos[1] in self.hidden_columns)

    def is_protected(self, ref: str) -> bool:
        pos = parse_cell_ref(ref)
        return bool(pos) and any(p.covers(*pos) for p in self.protected_areas)

    # ---- 序列化（存入標註草稿、內嵌到頁面） ----
    def to_json(self) -> dict:
        return {
            "rowCount": self.row_count,
            "columnCount": self.column_count,
            "cells": [
                {"ref": ref, "text": text, "error": error}
                for ref, (text, error) in self.cells.items()
            ],
            "merges": [{"start": s, "end": e} for s, e in self.merges],
            "hiddenRows": list(self.hidden_rows),
            "hiddenColumns": list(self.hidden_columns),
        }

    @classmethod
    def from_json(cls, data: dict) -> GridSnapshot:
        return cls(
            row_count=int(data["rowCount"]),
            column_count=int(data["columnCount"]),
            cells={c["ref"]: (c["text"], bool(c["error"])) for c in data.get("cells", [])},
            merges=[(m["start"], m["end"]) for m in data.get("merges", [])],
            hidden_rows=[int(r) for r in data.get("hiddenRows", [])],
            hidden_columns=[int(c) for c in data.get("hiddenColumns", [])],
        )
