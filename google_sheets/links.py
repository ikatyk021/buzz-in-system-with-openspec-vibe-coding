"""試算表連結驗證（google-sheets-integration spec「試算表連結驗證」、SpecKit research R7）。

只接受 `https://docs.google.com/spreadsheets/d/<ID>`（或 `/spreadsheets/u/<n>/d/<ID>`），
在連線 Google 之前就拒絕不合格的連結。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from .errors import SheetsError

MAX_LINK_LENGTH = 2000
_SHEET_PATH = re.compile(r"^/spreadsheets(?:/u/\d+)?/d/([A-Za-z0-9_-]{20,100})(?:/|$)")
_HASH_GID = re.compile(r"(?:^|&)gid=([^&]*)")
_GID = re.compile(r"^\d{1,10}$")


@dataclass(frozen=True)
class SheetLink:
    spreadsheet_id: str
    gid: int | None


def parse_sheet_link(text) -> SheetLink:
    if not isinstance(text, str):
        raise SheetsError("SHEET_LINK_INVALID")
    text = text.strip()
    if not text or len(text) > MAX_LINK_LENGTH:
        raise SheetsError("SHEET_LINK_INVALID")
    try:
        parts = urlsplit(text)
    except ValueError:
        raise SheetsError("SHEET_LINK_INVALID") from None
    if parts.scheme != "https" or parts.hostname != "docs.google.com" or parts.port is not None:
        raise SheetsError("SHEET_LINK_INVALID")
    match = _SHEET_PATH.match(parts.path)
    if not match:
        raise SheetsError("SHEET_LINK_INVALID")
    gid_raw = None
    query_gid = parse_qs(parts.query, keep_blank_values=True).get("gid")
    if query_gid:
        gid_raw = query_gid[0]
    else:
        hash_gid = _HASH_GID.search(parts.fragment)
        if hash_gid:
            gid_raw = hash_gid.group(1)
    gid = None
    if gid_raw is not None:
        if not _GID.match(gid_raw):
            raise SheetsError("SHEET_GID_INVALID")
        gid = int(gid_raw)
    return SheetLink(match.group(1), gid)


def spreadsheet_url(spreadsheet_id: str, sheet_id: int | None = None) -> str:
    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    return f"{url}#gid={sheet_id}" if sheet_id is not None else url
