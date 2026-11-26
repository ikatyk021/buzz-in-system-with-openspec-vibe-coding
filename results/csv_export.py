"""活動結果 CSV（result-export spec；design D8；SpecKit `contracts/csv-format.md`）。

- 欄位：題號、小題、題目狀態、組別、搶答順位、是否搶答成功、送出時間（秒）、答案。不含學生個資。
- 已結束的題目：每個參與組別、每個小題各一列；先依順位列出已送出的組別，再依組號列出未送出的組別。
- 作答中、未開放的題目各一列，只有題號與題目狀態。
- 編碼：UTF-8 with BOM、CRLF；只對 `=`、`@` 開頭的內容加 `'`（SpecKit 005 Clarifications Q3）；
  含 `,`、`"`、CR、LF 的欄位以雙引號包住，內部的 `"` 寫成 `""`。不使用 `csv` 模組，規則才能逐條對應。
"""

from __future__ import annotations

from urllib.parse import quote

from django.utils import timezone

from activities.services import group_name

from .reader import ANSWERING, CLOSED, QuestionOutcome

HEADERS = ["題號", "小題", "題目狀態", "組別", "搶答順位", "是否搶答成功", "送出時間（秒）", "答案"]
STATUS_TEXT = {CLOSED: "已結束", ANSWERING: "作答中"}
NOT_OPENED_TEXT = "未開放"
UNSENT = "未送出"
ASCII_FILENAME = "activity-results.csv"


def neutralize(value: str) -> str:
    """防公式注入：只對以 = 或 @ 開頭的內容加上 '；+、-、Tab、CR 開頭維持原樣。"""
    return "'" + value if value[:1] in ("=", "@") else value


def escape(value: str) -> str:
    """含逗號、雙引號、CR 或 LF 時以雙引號包住，內部的雙引號寫成兩個。"""
    if any(ch in value for ch in ',"\r\n'):
        return '"' + value.replace('"', '""') + '"'
    return value


def encode_field(value: str) -> str:
    return escape(neutralize(value))


def encode(rows: list[list[str]]) -> bytes:
    """BOM＋每一列（含最後一列）以 CRLF 結尾。"""
    text = "".join(",".join(encode_field(v) for v in row) + "\r\n" for row in rows)
    return ("﻿" + text).encode("utf-8")


def data_rows(outcomes: list[QuestionOutcome]) -> list[list[str]]:
    rows: list[list[str]] = []
    for o in outcomes:
        if o.status != CLOSED:
            rows.append([o.label, "", STATUS_TEXT.get(o.status, NOT_OPENED_TEXT), "", "", "", "", ""])
            continue
        sent = {s.group_number for s in o.submissions}
        for s in o.submissions:
            for part in o.parts:
                rows.append(
                    [
                        o.label,
                        (part.part_label or "") if o.is_group else "",
                        STATUS_TEXT[CLOSED],
                        group_name(s.group_number),
                        str(s.rank),
                        "是" if s.rank == 1 else "否",
                        s.elapsed,
                        s.answers.get(part.part_index, ""),
                    ]
                )
        for number in sorted(g for g in o.participants if g not in sent):
            for part in o.parts:
                rows.append(
                    [
                        o.label,
                        (part.part_label or "") if o.is_group else "",
                        STATUS_TEXT[CLOSED],
                        group_name(number),
                        UNSENT,
                        "否",
                        "",
                        "",
                    ]
                )
    return rows


def filename(activity) -> str:
    """搶答結果_YYYYMMDD-HHmm.csv（活動開始時間，台灣時間）。"""
    return f"搶答結果_{timezone.localtime(activity.started_at):%Y%m%d-%H%M}.csv"


def content_disposition(activity) -> str:
    return f"attachment; filename=\"{ASCII_FILENAME}\"; filename*=UTF-8''{quote(filename(activity))}"
