"""Google Sheets API v4 的呼叫（design D6、D7、D12；SpecKit `sheetsGateway.ts`）。

只取本系統需要的欄位（`fields` 遮罩）；錯誤以 GoogleHttpError 丟出，由 SheetsService 轉成訊息。
FakeGoogle（testing.py）實作同一組方法，測試以它取代本類別。
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from .grid import GridArea, GridSnapshot, ProtectedArea, quote_sheet, to_cell_ref
from .http import google_request

BASE = "https://sheets.googleapis.com/v4/spreadsheets"
METADATA_KEYS = ("qimport.set", "qimport.row", "qimport.col")

GRID_FIELDS = (
    "sheets(merges,protectedRanges(range,unprotectedRanges,warningOnly,requestingUserCanEdit),"
    "data(rowMetadata(hiddenByUser,hiddenByFilter),columnMetadata(hiddenByUser),"
    "rowData(values(formattedValue,effectiveValue(errorValue)))))"
)


def _area(grid_range: dict | None) -> GridArea:
    """Google GridRange（0 起算、結尾不含、缺少表示到邊界）→ GridArea（1 起算、含頭尾）。"""
    r = grid_range or {}
    return GridArea(
        start_row=r.get("startRowIndex", 0) + 1,
        start_col=r.get("startColumnIndex", 0) + 1,
        end_row=r.get("endRowIndex"),
        end_col=r.get("endColumnIndex"),
    )


def protected_areas(ranges: list[dict] | None) -> list[ProtectedArea]:
    """只保留目前使用者不能編輯、且不是「只顯示警告」的保護（sheets-writeback-csv-export D6）。"""
    out = []
    for p in ranges or []:
        if p.get("warningOnly") or p.get("requestingUserCanEdit") is True:
            continue
        out.append(
            ProtectedArea(_area(p.get("range")), tuple(_area(u) for u in p.get("unprotectedRanges") or []))
        )
    return out


@dataclass(frozen=True)
class SheetTab:
    sheet_id: int
    title: str


@dataclass(frozen=True)
class SpreadsheetInfo:
    title: str
    sheets: list[SheetTab]


@dataclass(frozen=True)
class MetadataEntry:
    """本系統附加在試算表上的一筆 developer metadata（design D7）。

    `location_type` 為 SHEET、ROW 或 COLUMN；`index` 為列或欄的位置（0 起算），SHEET 時為 None。
    """

    key: str
    value: str
    location_type: str
    sheet_id: int
    index: int | None = None


def _url(spreadsheet_id: str, suffix: str = "") -> str:
    return f"{BASE}/{quote(spreadsheet_id, safe='')}{suffix}"


def _entry(meta: dict) -> MetadataEntry | None:
    key = meta.get("metadataKey")
    value = meta.get("metadataValue")
    if key not in METADATA_KEYS or not isinstance(value, str):
        return None
    loc = meta.get("location") or {}
    kind = loc.get("locationType")
    if kind == "SHEET" and isinstance(loc.get("sheetId"), int):
        return MetadataEntry(key, value, "SHEET", loc["sheetId"])
    dim = loc.get("dimensionRange")
    if kind in ("ROW", "COLUMN") and isinstance(dim, dict):
        return MetadataEntry(key, value, kind, dim.get("sheetId", 0), dim.get("startIndex", 0))
    return None


def _api_location(entry: MetadataEntry) -> dict:
    if entry.location_type == "SHEET":
        return {"sheetId": entry.sheet_id}
    return {
        "dimensionRange": {
            "sheetId": entry.sheet_id,
            "dimension": "ROWS" if entry.location_type == "ROW" else "COLUMNS",
            "startIndex": entry.index,
            "endIndex": entry.index + 1,
        }
    }


def _lookup(key: str, sheet_id: int) -> dict:
    return {
        "developerMetadataLookup": {
            "metadataKey": key,
            "metadataLocation": {"sheetId": sheet_id},
            "locationMatchingStrategy": "INTERSECTING_LOCATION",
        }
    }


class SheetsGateway:
    def get_spreadsheet(self, token: str, spreadsheet_id: str) -> SpreadsheetInfo:
        body = google_request(
            "GET",
            _url(spreadsheet_id),
            token=token,
            query={"fields": "properties.title,sheets.properties(sheetId,title,index)"},
        ) or {}
        props = [s.get("properties") or {} for s in body.get("sheets") or []]
        props.sort(key=lambda p: p.get("index", 0))
        sheets = [SheetTab(p.get("sheetId", 0), p.get("title", "")) for p in props]
        return SpreadsheetInfo((body.get("properties") or {}).get("title", ""), sheets)

    def get_used_range(self, token: str, spreadsheet_id: str, sheet_title: str) -> tuple[int, int]:
        """以 values 回應計算實際使用範圍（列數, 欄數）；空白分頁為 (0, 0)。"""
        body = google_request(
            "GET",
            _url(spreadsheet_id, "/values/" + quote(quote_sheet(sheet_title), safe="")),
            token=token,
            query={"majorDimension": "ROWS", "valueRenderOption": "FORMATTED_VALUE", "fields": "values"},
        ) or {}
        rows = cols = 0
        for r, row in enumerate(body.get("values") or []):
            for c, value in enumerate(row or []):
                if value not in ("", None):
                    rows = max(rows, r + 1)
                    cols = max(cols, c + 1)
        return rows, cols

    def get_grid(
        self, token: str, spreadsheet_id: str, sheet_title: str, row_count: int, column_count: int
    ) -> GridSnapshot:
        body = google_request(
            "GET",
            _url(spreadsheet_id),
            token=token,
            query={
                "ranges": f"{quote_sheet(sheet_title)}!A1:{to_cell_ref(row_count, column_count)}",
                "includeGridData": "true",
                "fields": GRID_FIELDS,
            },
        ) or {}
        sheet = (body.get("sheets") or [{}])[0]
        data = (sheet.get("data") or [{}])[0]
        cells = {}
        for r, row in enumerate(data.get("rowData") or []):
            for c, value in enumerate(row.get("values") or []):
                text = value.get("formattedValue") or ""
                error = "errorValue" in (value.get("effectiveValue") or {})
                if text or error:
                    cells[to_cell_ref(r + 1, c + 1)] = (text, error)
        merges = []
        for m in sheet.get("merges") or []:
            start_row, start_col = m.get("startRowIndex", 0), m.get("startColumnIndex", 0)
            if start_row < row_count and start_col < column_count:
                merges.append(
                    (
                        to_cell_ref(start_row + 1, start_col + 1),
                        to_cell_ref(m.get("endRowIndex", 1), m.get("endColumnIndex", 1)),
                    )
                )
        hidden_rows = [
            i + 1
            for i, meta in enumerate(data.get("rowMetadata") or [])
            if meta.get("hiddenByUser") or meta.get("hiddenByFilter")
        ]
        hidden_columns = [
            i + 1 for i, meta in enumerate(data.get("columnMetadata") or []) if meta.get("hiddenByUser")
        ]
        return GridSnapshot(
            row_count,
            column_count,
            cells,
            merges,
            hidden_rows,
            hidden_columns,
            protected_areas(sheet.get("protectedRanges")),
        )

    def search_metadata(self, token: str, spreadsheet_id: str, sheet_id: int) -> list[MetadataEntry]:
        body = google_request(
            "POST",
            _url(spreadsheet_id, "/developerMetadata:search"),
            token=token,
            json_body={"dataFilters": [_lookup(key, sheet_id) for key in METADATA_KEYS]},
        ) or {}
        entries = []
        for matched in body.get("matchedDeveloperMetadata") or []:
            entry = _entry(matched.get("developerMetadata") or {})
            if entry is not None:
                entries.append(entry)
        return entries

    def replace_metadata(
        self, token: str, spreadsheet_id: str, sheet_id: int, entries: list[MetadataEntry]
    ) -> None:
        """一次 batchUpdate：先刪除本分頁本系統的三種 metadata，再建立新的（整批成功或整批失敗）。"""
        requests = [{"deleteDeveloperMetadata": {"dataFilter": _lookup(k, sheet_id)}} for k in METADATA_KEYS]
        requests += [
            {
                "createDeveloperMetadata": {
                    "developerMetadata": {
                        "metadataKey": e.key,
                        "metadataValue": e.value,
                        # 只有本系統的 Google Cloud 專案看得到（與 SpecKit 相同，design D7）
                        "visibility": "PROJECT",
                        "location": _api_location(e),
                    }
                }
            }
            for e in entries
        ]
        google_request(
            "POST", _url(spreadsheet_id, ":batchUpdate"), token=token, json_body={"requests": requests}
        )

    def update_values(
        self, token: str, spreadsheet_id: str, sheet_title: str, updates: list[tuple[str, str]]
    ) -> None:
        google_request(
            "POST",
            _url(spreadsheet_id, "/values:batchUpdate"),
            token=token,
            json_body={
                "valueInputOption": "RAW",
                "data": [
                    {"range": f"{quote_sheet(sheet_title)}!{cell}", "values": [[value]]}
                    for cell, value in updates
                ],
            },
        )
