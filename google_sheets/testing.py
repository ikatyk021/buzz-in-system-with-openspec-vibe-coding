"""FakeGoogle：記憶體中的假 Google，供自動化測試使用（design D16；SpecKit `fakeGoogle.ts`）。

同時實作 OAuthClient 與 SheetsGateway 的方法。不連網、不使用任何真實憑證；權杖與授權碼都在執行時
隨機產生，機敏資料掃描測試會檢查它們不會出現在回應或紀錄中。

- 試算表：分頁、格子文字與公式錯誤、合併範圍、隱藏列欄、權限（edit／view／none）、是否為原生試算表。
- Developer metadata：依 Google 的規則在插入／刪除列欄時移動或刪除；其他 Google Cloud 專案的
  metadata（visibility PROJECT）本系統搜尋不到、也刪不到。
- 錯誤注入：`fail(方法名稱, status, reason)`。
- 受保護範圍（寫回用）：`protect(...)`；`get_grid` 回傳目前使用者不能編輯的範圍，`update_values` 寫到這些格子時
  以 403 拒絕且不寫入任何格子。每次 `update_values` 的內容記錄在 `writes`。
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from .gateway import METADATA_KEYS, MetadataEntry, SheetTab, SpreadsheetInfo, protected_areas
from .grid import GridArea, GridSnapshot, letters_to_col, parse_cell_ref, to_cell_ref
from .http import GoogleHttpError
from .oauth import AUTH_URL, SPREADSHEETS_SCOPE, TokenSet

OUR_PROJECT = "ours"


@dataclass
class FakeSheet:
    sheet_id: int
    title: str
    cells: dict[tuple[int, int], tuple[str, bool]] = field(default_factory=dict)
    merges: list[list[int]] = field(default_factory=list)  # [列1, 欄1, 列2, 欄2]，1 起算、含頭尾
    hidden_rows: set[int] = field(default_factory=set)
    hidden_columns: set[int] = field(default_factory=set)
    protected_ranges: list[dict] = field(default_factory=list)  # Google ProtectedRange 的形狀

    def set(self, ref: str, text: str, error: bool = False):
        row, col = parse_cell_ref(ref)
        if text == "" and not error:
            self.cells.pop((row, col), None)
        else:
            self.cells[(row, col)] = (text, error)

    def text(self, ref: str) -> str:
        return self.cells.get(parse_cell_ref(ref), ("", False))[0]

    def merge(self, start: str, end: str):
        (r1, c1), (r2, c2) = parse_cell_ref(start), parse_cell_ref(end)
        self.merges.append([r1, c1, r2, c2])


@dataclass
class FakeMetadata:
    project: str
    key: str
    value: str
    location_type: str  # SHEET | ROW | COLUMN
    sheet_id: int
    index: int | None = None


@dataclass
class FakeSpreadsheet:
    spreadsheet_id: str
    title: str
    sheets: list[FakeSheet]
    permission: str = "edit"  # edit | view | none
    native: bool = True
    metadata: list[FakeMetadata] = field(default_factory=list)

    def sheet(self, sheet_id: int | None = None, title: str | None = None) -> FakeSheet | None:
        for s in self.sheets:
            if (sheet_id is not None and s.sheet_id == sheet_id) or (title is not None and s.title == title):
                return s
        return None


def new_spreadsheet_id() -> str:
    return "fake" + secrets.token_hex(14)


class FakeGoogle:
    def __init__(self):
        self.spreadsheets: dict[str, FakeSpreadsheet] = {}
        self.email = "teacher@example.com"
        self.granted_scope = f"openid https://www.googleapis.com/auth/userinfo.email {SPREADSHEETS_SCOPE}"
        self.calls: list[str] = []
        self.failures: dict[str, list[tuple[int, str]]] = {}
        self.pending_codes: dict[str, str] = {}  # 授權碼 → code_challenge
        self.access_tokens: dict[str, float] = {}  # access token → 到期時間
        self.refresh_tokens: set[str] = set()
        self.revoked: list[str] = []
        self.issued_secrets: list[str] = []  # 所有發出的權杖與授權碼（機敏掃描用）
        self.writes: list[list[tuple[str, str]]] = []  # 每次成功的 update_values 內容

    # ------------------------------------------------------------ 測試輔助
    def add(self, spreadsheet: FakeSpreadsheet) -> FakeSpreadsheet:
        self.spreadsheets[spreadsheet.spreadsheet_id] = spreadsheet
        return spreadsheet

    def fail(self, method: str, status: int, reason: str = "UNKNOWN", times: int = 1):
        self.failures.setdefault(method, []).extend([(status, reason)] * times)

    def _call(self, method: str):
        self.calls.append(method)
        queue = self.failures.get(method)
        if queue:
            status, reason = queue.pop(0)
            raise GoogleHttpError(status, reason)

    def approve(self, auth_url: str) -> str:
        """模擬老師在 Google 頁面按「同意」：回傳要帶回系統的授權碼。"""
        params = parse_qs(urlsplit(auth_url).query)
        code = "fake-code-" + secrets.token_urlsafe(16)
        self.pending_codes[code] = params["code_challenge"][0]
        self.issued_secrets.append(code)
        return code

    def invalidate_access_tokens(self):
        """讓所有 access token 失效（Google 回 401），refresh token 仍可延續。"""
        self.access_tokens.clear()

    def revoke_everything(self):
        """模擬老師在 Google「第三方存取」中移除本系統：延續時回 invalid_grant。"""
        self.access_tokens.clear()
        self.refresh_tokens.clear()

    def protect(
        self,
        spreadsheet_id: str,
        sheet_id: int,
        area: GridArea,
        *,
        exceptions: tuple[GridArea, ...] = (),
        warning_only: bool = False,
        can_edit: bool = False,
    ):
        """加上受保護範圍（以 Google ProtectedRange 的形狀保存，讀取時與真實 gateway 共用轉換）。"""
        sheet = self.spreadsheets[spreadsheet_id].sheet(sheet_id=sheet_id)
        sheet.protected_ranges.append(
            {
                "range": _grid_range(area),
                "unprotectedRanges": [_grid_range(e) for e in exceptions],
                "warningOnly": warning_only,
                "requestingUserCanEdit": can_edit,
            }
        )

    def our_metadata(self, spreadsheet_id: str) -> list[FakeMetadata]:
        return [m for m in self.spreadsheets[spreadsheet_id].metadata if m.project == OUR_PROJECT]

    def add_foreign_metadata(self, spreadsheet_id: str, entry: MetadataEntry, project="speckit"):
        self.spreadsheets[spreadsheet_id].metadata.append(
            FakeMetadata(project, entry.key, entry.value, entry.location_type, entry.sheet_id, entry.index)
        )

    # ------------------------------------------------------------ 列欄插入與刪除（依 Google 的規則）
    def insert_rows(self, spreadsheet_id: str, sheet_id: int, before_row: int, count: int):
        self._insert(spreadsheet_id, sheet_id, before_row, count, axis=0)

    def insert_columns(self, spreadsheet_id: str, sheet_id: int, before_col: int, count: int):
        self._insert(spreadsheet_id, sheet_id, before_col, count, axis=1)

    def delete_rows(self, spreadsheet_id: str, sheet_id: int, start_row: int, count: int):
        self._delete(spreadsheet_id, sheet_id, start_row, count, axis=0)

    def delete_columns(self, spreadsheet_id: str, sheet_id: int, start_col: int, count: int):
        self._delete(spreadsheet_id, sheet_id, start_col, count, axis=1)

    def _insert(self, spreadsheet_id, sheet_id, at, count, axis):
        book = self.spreadsheets[spreadsheet_id]
        sheet = book.sheet(sheet_id=sheet_id)
        shift = lambda n: n + count if n >= at else n  # noqa: E731
        sheet.cells = {
            ((shift(r), c) if axis == 0 else (r, shift(c))): v for (r, c), v in sheet.cells.items()
        }
        for m in sheet.merges:
            lo, hi = (0, 2) if axis == 0 else (1, 3)
            if m[lo] >= at:
                m[lo] += count
                m[hi] += count
            elif m[hi] >= at:
                m[hi] += count
        if axis == 0:
            sheet.hidden_rows = {shift(r) for r in sheet.hidden_rows}
        else:
            sheet.hidden_columns = {shift(c) for c in sheet.hidden_columns}
        kind = "ROW" if axis == 0 else "COLUMN"
        for m in book.metadata:
            if m.sheet_id == sheet_id and m.location_type == kind and m.index + 1 >= at:
                m.index += count

    def _delete(self, spreadsheet_id, sheet_id, start, count, axis):
        book = self.spreadsheets[spreadsheet_id]
        sheet = book.sheet(sheet_id=sheet_id)
        end = start + count - 1

        def shift(n):
            return n - count if n > end else n

        cells = {}
        for (r, c), v in sheet.cells.items():
            n = r if axis == 0 else c
            if start <= n <= end:
                continue
            cells[(shift(r), c) if axis == 0 else (r, shift(c))] = v
        sheet.cells = cells
        merges = []
        lo, hi = (0, 2) if axis == 0 else (1, 3)
        for m in sheet.merges:
            a, b = m[lo], m[hi]
            kept = [n for n in range(a, b + 1) if not start <= n <= end]
            if not kept:
                continue
            m[lo], m[hi] = shift(kept[0]), shift(kept[-1])
            merges.append(m)
        sheet.merges = merges
        if axis == 0:
            sheet.hidden_rows = {shift(r) for r in sheet.hidden_rows if not start <= r <= end}
        else:
            sheet.hidden_columns = {shift(c) for c in sheet.hidden_columns if not start <= c <= end}
        kind = "ROW" if axis == 0 else "COLUMN"
        kept_meta = []
        for m in book.metadata:
            if m.sheet_id == sheet_id and m.location_type == kind:
                pos = m.index + 1
                if start <= pos <= end:
                    continue  # 附在被刪除的列或欄上的 metadata 一併刪除
                m.index = shift(pos) - 1
            kept_meta.append(m)
        book.metadata = kept_meta

    # ------------------------------------------------------------ OAuthClient
    def build_auth_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        params = {
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    def _issue(self, with_refresh: bool) -> TokenSet:
        access = "fake-access-" + secrets.token_urlsafe(24)
        self.access_tokens[access] = time.time() + 3600
        self.issued_secrets.append(access)
        refresh = None
        if with_refresh:
            refresh = "fake-refresh-" + secrets.token_urlsafe(24)
            self.refresh_tokens.add(refresh)
            self.issued_secrets.append(refresh)
        return TokenSet(access, refresh, self.granted_scope, 3600)

    def exchange_code(self, code: str, code_verifier: str, redirect_uri: str) -> TokenSet:
        self._call("exchange_code")
        challenge = self.pending_codes.pop(code, None)
        digest = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).decode().rstrip("=")
        if challenge is None or challenge != digest:
            raise GoogleHttpError(400, "invalid_grant")
        return self._issue(with_refresh=True)

    def refresh(self, refresh_token: str) -> TokenSet:
        self._call("refresh")
        if refresh_token not in self.refresh_tokens:
            raise GoogleHttpError(400, "invalid_grant")
        return self._issue(with_refresh=False)

    def revoke(self, token: str) -> None:
        self._call("revoke")
        self.revoked.append(token)
        self.refresh_tokens.discard(token)
        self.access_tokens.pop(token, None)

    def fetch_email(self, access_token: str) -> str:
        self._call("fetch_email")
        self._check_token(access_token)
        return self.email

    # ------------------------------------------------------------ SheetsGateway
    def _check_token(self, token: str):
        expires = self.access_tokens.get(token)
        if expires is None or expires < time.time():
            raise GoogleHttpError(401, "UNAUTHENTICATED")

    def _book(self, token: str, spreadsheet_id: str, write: bool = False) -> FakeSpreadsheet:
        self._check_token(token)
        book = self.spreadsheets.get(spreadsheet_id)
        if book is None:
            raise GoogleHttpError(404, "NOT_FOUND")
        if book.permission == "none" or (write and book.permission != "edit"):
            raise GoogleHttpError(403, "PERMISSION_DENIED")
        if not book.native:
            raise GoogleHttpError(400, "FAILED_PRECONDITION")
        return book

    def _sheet_by_title(self, book: FakeSpreadsheet, title: str) -> FakeSheet:
        sheet = book.sheet(title=title)
        if sheet is None:
            raise GoogleHttpError(400, "INVALID_ARGUMENT")
        return sheet

    def get_spreadsheet(self, token: str, spreadsheet_id: str) -> SpreadsheetInfo:
        self._call("get_spreadsheet")
        book = self._book(token, spreadsheet_id)
        return SpreadsheetInfo(book.title, [SheetTab(s.sheet_id, s.title) for s in book.sheets])

    def get_used_range(self, token: str, spreadsheet_id: str, sheet_title: str) -> tuple[int, int]:
        self._call("get_used_range")
        sheet = self._sheet_by_title(self._book(token, spreadsheet_id), sheet_title)
        rows = max((r for (r, _c), (t, e) in sheet.cells.items() if t or e), default=0)
        cols = max((c for (_r, c), (t, e) in sheet.cells.items() if t or e), default=0)
        return rows, cols

    def get_grid(self, token, spreadsheet_id, sheet_title, row_count, column_count) -> GridSnapshot:
        self._call("get_grid")
        sheet = self._sheet_by_title(self._book(token, spreadsheet_id), sheet_title)
        cells = {
            to_cell_ref(r, c): v
            for (r, c), v in sorted(sheet.cells.items())
            if r <= row_count and c <= column_count
        }
        merges = [
            (to_cell_ref(m[0], m[1]), to_cell_ref(m[2], m[3]))
            for m in sheet.merges
            if m[0] <= row_count and m[1] <= column_count
        ]
        return GridSnapshot(
            row_count,
            column_count,
            cells,
            merges,
            sorted(r for r in sheet.hidden_rows if r <= row_count),
            sorted(c for c in sheet.hidden_columns if c <= column_count),
            # 與 Google 相同：回傳整個分頁的受保護範圍（不受讀取範圍限制）
            protected_areas(sheet.protected_ranges),
        )

    def search_metadata(self, token: str, spreadsheet_id: str, sheet_id: int) -> list[MetadataEntry]:
        self._call("search_metadata")
        book = self._book(token, spreadsheet_id)
        return [
            MetadataEntry(m.key, m.value, m.location_type, m.sheet_id, m.index)
            for m in book.metadata
            if m.project == OUR_PROJECT and m.sheet_id == sheet_id and m.key in METADATA_KEYS
        ]

    def replace_metadata(self, token, spreadsheet_id, sheet_id, entries: list[MetadataEntry]) -> None:
        self._call("replace_metadata")
        book = self._book(token, spreadsheet_id, write=True)
        kept = [
            m
            for m in book.metadata
            if not (m.project == OUR_PROJECT and m.sheet_id == sheet_id and m.key in METADATA_KEYS)
        ]
        kept += [
            FakeMetadata(OUR_PROJECT, e.key, e.value, e.location_type, e.sheet_id, e.index) for e in entries
        ]
        book.metadata = kept  # 整批取代：前面任何錯誤都不會留下部分結果

    def update_values(self, token, spreadsheet_id, sheet_title, updates: list[tuple[str, str]]) -> None:
        self._call("update_values")
        sheet = self._sheet_by_title(self._book(token, spreadsheet_id, write=True), sheet_title)
        locked = protected_areas(sheet.protected_ranges)
        if any(p.covers(*parse_cell_ref(cell)) for cell, _v in updates for p in locked):
            raise GoogleHttpError(403, "PERMISSION_DENIED")  # 整批拒絕，不寫入任何格子
        for cell, value in updates:
            sheet.set(cell, value)
        self.writes.append(list(updates))


def area_of(a1: str) -> GridArea:
    """測試用："G5"、"G5:H6"、整欄 "G:G"、整列 "5:5" 轉成 GridArea。"""
    start, _, end = a1.partition(":")
    end = end or start
    if start.isalpha():
        return GridArea(1, letters_to_col(start), None, letters_to_col(end))
    if start.isdigit():
        return GridArea(int(start), 1, int(end), None)
    (r1, c1), (r2, c2) = parse_cell_ref(start), parse_cell_ref(end)
    return GridArea(r1, c1, r2, c2)


def _grid_range(area: GridArea) -> dict:
    """GridArea（1 起算、含頭尾）→ Google GridRange（0 起算、結尾不含，到邊界時省略）。"""
    out = {"startRowIndex": area.start_row - 1, "startColumnIndex": area.start_col - 1}
    if area.end_row is not None:
        out["endRowIndex"] = area.end_row
    if area.end_col is not None:
        out["endColumnIndex"] = area.end_col
    return out


# ---------------------------------------------------------------- 虛構的範例學習單


def single_sample(spreadsheet_id: str | None = None, title="單題範例（測試）") -> FakeSpreadsheet:
    """仿「單題範例」版面：6 題，題目 C～F 合併、作答 G～H 合併，題目之間空一列（內容為虛構）。"""
    sheet = FakeSheet(0, "學習單")
    sheet.set("B2", "第一單元學習單（測試用）")
    sheet.set("B4", "題號")
    sheet.set("C4", "題目")
    sheet.set("G4", "作答")
    for n, row in enumerate((5, 7, 9, 11, 13, 15), start=1):
        sheet.set(f"B{row}", str(n))
        sheet.set(f"C{row}", f"測試題目 {n}：請說明虛構概念 {n}。")
        sheet.merge(f"C{row}", f"F{row}")
        sheet.merge(f"G{row}", f"H{row}")
    return FakeSpreadsheet(spreadsheet_id or new_spreadsheet_id(), title, [sheet])


def group_sample(spreadsheet_id: str | None = None, title="題組範例（測試）") -> FakeSpreadsheet:
    """仿「題組範例」版面：第 1、2 題各 2 個小題（作答 H 欄），第 3、4 題單題（作答 G 欄）。"""
    sheet = FakeSheet(0, "學習單")
    sheet.set("B2", "第二單元學習單（測試用）")
    sheet.set("B4", "題號")
    sheet.set("C4", "題目")
    sheet.set("G4", "作答")
    for n, row in ((1, 5), (2, 8)):
        sheet.set(f"B{row}", str(n))
        sheet.merge(f"B{row}", f"B{row + 1}")
        for k in (0, 1):
            sheet.set(f"C{row + k}", f"測試題組 {n} 的小題 {k + 1}")
            sheet.set(f"G{row + k}", f"（{k + 1}）")
    for n, row in ((3, 11), (4, 13)):
        sheet.set(f"B{row}", str(n))
        sheet.set(f"C{row}", f"測試題目 {n}：虛構的單題。")
        sheet.merge(f"C{row}", f"F{row}")
    return FakeSpreadsheet(spreadsheet_id or new_spreadsheet_id(), title, [sheet])


@contextmanager
def fake_google(fake: FakeGoogle | None = None):
    """以 FakeGoogle 取代系統取得 OAuth client 與 Sheets gateway 的函式。"""
    fake = fake or FakeGoogle()
    with (
        mock.patch("google_sheets.services.get_oauth_client", return_value=fake),
        mock.patch("google_sheets.services.get_gateway", return_value=fake),
    ):
        yield fake


class FakeGoogleMixin:
    """TestCase 用：每個測試都有一個新的 FakeGoogle（`self.google`）。"""

    def setUp(self):
        super().setUp()
        manager = fake_google()
        self.google = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
