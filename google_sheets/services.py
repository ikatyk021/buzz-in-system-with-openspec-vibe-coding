"""Google 串接的服務層（design D3～D7、D12）。

- `GoogleAuthService`：開始連結、處理回呼、取得 access token（自動延續）、中斷連結。
- `SheetsService`：讀取學習單、取代試算表上的標註、依標註定位作答格、寫入指定格子。

取得 OAuth client 與 Sheets gateway 一律經過 `get_oauth_client()`／`get_gateway()`，測試以 FakeGoogle 取代。
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from . import codec
from .crypto import TokenCipher, TokenDecryptError
from .errors import SheetsError, map_google_error
from .gateway import MetadataEntry, SheetsGateway, SheetTab
from .grid import GRID_PADDING, MAX_GRID_COLUMNS, MAX_GRID_ROWS, GridSnapshot, is_valid_cell_ref, parse_cell_ref
from .http import GoogleHttpError
from .models import GoogleConnection, OAuthState
from .oauth import OAuthClient, TokenSet, pkce_pair

logger = logging.getLogger("google_sheets")

STATE_TTL = timedelta(minutes=10)
REFRESH_MARGIN = timedelta(seconds=60)

# 回呼的結果（畫面訊息見 questions.views）
CONNECTED = "connected"
DENIED = "denied"
SCOPE_MISSING = "scope_missing"
STATE_INVALID = "state_invalid"
CONNECT_ERROR = "error"


def get_oauth_client() -> OAuthClient:
    return OAuthClient(settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET)


def get_gateway() -> SheetsGateway:
    return SheetsGateway()


def is_configured() -> bool:
    return bool(settings.GOOGLE_CONFIGURED)


def _session_hash(session_key: str | None) -> str:
    return hashlib.sha256((session_key or "").encode("utf-8")).hexdigest()


# ====================================================================== 授權


class GoogleAuthService:
    def __init__(self):
        self.client = get_oauth_client()
        # 未設定 Google 串接時沒有加密金鑰；各操作會先回報「尚未設定」，不會用到 cipher
        self.cipher = TokenCipher() if is_configured() else None

    # ---- 連結 ----
    def start(self, user, session_key: str, redirect_uri: str) -> str:
        """建立 10 分鐘有效的連結請求，回傳 Google 授權頁網址。"""
        if not is_configured():
            raise SheetsError("GOOGLE_NOT_CONFIGURED")
        now = timezone.now()
        OAuthState.objects.filter(expires_at__lt=now).delete()
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(32)
        OAuthState.objects.create(
            state=state,
            user=user,
            session_hash=_session_hash(session_key),
            code_verifier_enc=self.cipher.encrypt(verifier),
            redirect_uri=redirect_uri,
            created_at=now,
            expires_at=now + STATE_TTL,
        )
        return self.client.build_auth_url(state=state, code_challenge=challenge, redirect_uri=redirect_uri)

    def _take_state(self, user, session_key: str, state: str) -> OAuthState | None:
        if not state or len(state) > 200:
            return None
        row = OAuthState.objects.filter(pk=state).first()
        if row is None:
            return None
        deleted, _ = OAuthState.objects.filter(pk=state).delete()  # 只能用一次
        if (
            not deleted
            or row.user_id != user.pk
            or row.session_hash != _session_hash(session_key)
            or row.expires_at < timezone.now()
        ):
            return None
        return row

    def finish(self, user, session_key: str, *, state: str, code: str, error: str) -> tuple[str, str | None]:
        """處理 Google 回呼，回傳 (結果, Google 帳號)。失敗時不保存任何授權。"""
        if not is_configured():
            return CONNECT_ERROR, None
        row = self._take_state(user, session_key, state)
        if row is None:
            return STATE_INVALID, None
        if error:
            return (DENIED if error == "access_denied" else CONNECT_ERROR), None
        if not code or len(code) > 2000:
            return CONNECT_ERROR, None
        try:
            verifier = self.cipher.decrypt(row.code_verifier_enc)
            tokens = self.client.exchange_code(code, verifier, row.redirect_uri)
        except (GoogleHttpError, TokenDecryptError) as exc:
            logger.warning("Google 授權碼交換失敗：%s", getattr(exc, "status", type(exc).__name__))
            return CONNECT_ERROR, None
        if not tokens.has_spreadsheets_scope or not tokens.refresh_token:
            self._revoke_quietly(tokens.refresh_token or tokens.access_token)
            return SCOPE_MISSING if not tokens.has_spreadsheets_scope else CONNECT_ERROR, None
        try:
            email = self.client.fetch_email(tokens.access_token)
        except GoogleHttpError as exc:
            logger.warning("取得 Google 帳號失敗：status=%s", exc.status)
            self._revoke_quietly(tokens.refresh_token)
            return CONNECT_ERROR, None
        now = timezone.now()
        GoogleConnection.objects.update_or_create(
            user=user,
            defaults={
                "google_email": email,
                "refresh_token_enc": self.cipher.encrypt(tokens.refresh_token),
                "access_token_enc": self.cipher.encrypt(tokens.access_token),
                "access_token_expires_at": now + timedelta(seconds=tokens.expires_in),
                "scopes": tokens.scope,
                "connected_at": now,
                "last_used_at": now,
            },
        )
        return CONNECTED, email

    # ---- 使用 ----
    def access_token(self, user, force_refresh: bool = False) -> str:
        """回傳可用的 access token；剩餘不到 60 秒就以 refresh token 延續（spec「授權的保存與延續」）。"""
        if not is_configured():
            raise SheetsError("GOOGLE_NOT_CONFIGURED")
        conn = GoogleConnection.objects.filter(user=user).first()
        if conn is None:
            raise SheetsError("GOOGLE_NOT_CONNECTED")
        now = timezone.now()
        try:
            if (
                not force_refresh
                and conn.access_token_enc
                and conn.access_token_expires_at
                and conn.access_token_expires_at - now > REFRESH_MARGIN
            ):
                token = self.cipher.decrypt(conn.access_token_enc)
                GoogleConnection.objects.filter(pk=conn.pk).update(last_used_at=now)
                return token
            refresh_token = self.cipher.decrypt(conn.refresh_token_enc)
        except TokenDecryptError:
            self.expire(user)
            raise SheetsError("GOOGLE_AUTH_EXPIRED") from None
        try:
            tokens = self.client.refresh(refresh_token)
        except GoogleHttpError as exc:
            if exc.reason == "invalid_grant" or exc.status in (400, 401):
                self.expire(user)
                raise SheetsError("GOOGLE_AUTH_EXPIRED") from None
            raise map_google_error(exc, "read") from None
        self._save_tokens(conn, tokens, now)
        return tokens.access_token

    def _save_tokens(self, conn: GoogleConnection, tokens: TokenSet, now):
        conn.access_token_enc = self.cipher.encrypt(tokens.access_token)
        conn.access_token_expires_at = now + timedelta(seconds=tokens.expires_in)
        if tokens.refresh_token:  # 延續時 Google 不一定回傳新的 refresh token
            conn.refresh_token_enc = self.cipher.encrypt(tokens.refresh_token)
        conn.last_used_at = now
        conn.save()

    def expire(self, user):
        """授權已失效：刪除保存的授權，回到未連結狀態。"""
        GoogleConnection.objects.filter(user=user).delete()

    # ---- 中斷 ----
    def disconnect(self, user) -> bool:
        """盡可能通知 Google 撤銷，再刪除保存的授權。回傳原本是否有連結。"""
        conn = GoogleConnection.objects.filter(user=user).first()
        if conn is None:
            return False
        if self.cipher is not None:
            try:
                self._revoke_quietly(self.cipher.decrypt(conn.refresh_token_enc))
            except TokenDecryptError:
                pass
        GoogleConnection.objects.filter(user=user).delete()
        return True

    def _revoke_quietly(self, token: str | None):
        if not token:
            return
        try:
            self.client.revoke(token)
        except GoogleHttpError as exc:
            logger.warning("撤銷 Google 授權失敗：status=%s", exc.status)


def connection_for(user) -> GoogleConnection | None:
    return GoogleConnection.objects.filter(user=user).first()


# ====================================================================== 試算表


@dataclass
class SheetData:
    spreadsheet_id: str
    spreadsheet_title: str
    sheets: list[SheetTab]
    sheet: SheetTab
    grid: GridSnapshot
    metadata: list[MetadataEntry]


class SheetsService:
    def __init__(self, auth: GoogleAuthService | None = None):
        self.auth = auth or GoogleAuthService()
        self.gateway = get_gateway()

    def _with_token(self, user, phase: str, fn):
        """取得 token 執行 fn；Google 回 401 時強制延續後重試一次（design D5）。"""
        token = self.auth.access_token(user)
        try:
            return fn(token)
        except GoogleHttpError as exc:
            if exc.status != 401:
                raise map_google_error(exc, phase) from None
        token = self.auth.access_token(user, force_refresh=True)
        try:
            return fn(token)
        except GoogleHttpError as exc:
            if exc.status == 401:
                self.auth.expire(user)
            raise map_google_error(exc, phase) from None

    # ---- 讀取（design D6） ----
    def read_sheet(self, user, spreadsheet_id: str, sheet_id: int | None) -> SheetData:
        def run(token):
            info = self.gateway.get_spreadsheet(token, spreadsheet_id)
            if sheet_id is None:
                sheet = info.sheets[0] if info.sheets else None
            else:
                sheet = next((s for s in info.sheets if s.sheet_id == sheet_id), None)
            if sheet is None:
                raise SheetsError("SHEET_TAB_NOT_FOUND", details={"sheets": info.sheets})
            rows, cols = self.gateway.get_used_range(token, spreadsheet_id, sheet.title)
            if rows == 0 or cols == 0:
                raise SheetsError("SHEET_EMPTY")
            if rows > MAX_GRID_ROWS or cols > MAX_GRID_COLUMNS:
                raise SheetsError(
                    "SHEET_TOO_LARGE",
                    message=(
                        f"這個分頁的使用範圍為 {rows} 列 × {cols} 欄，"
                        f"超過上限 {MAX_GRID_ROWS} 列 × {MAX_GRID_COLUMNS} 欄"
                    ),
                )
            metadata = self.gateway.search_metadata(token, spreadsheet_id, sheet.sheet_id)
            # 顯示範圍＝使用範圍＋2 列 2 欄，並涵蓋目前所有標註所在的格子（不超過上限）
            marked_rows, marked_cols = codec.annotated_extent(metadata)
            grid = self.gateway.get_grid(
                token,
                spreadsheet_id,
                sheet.title,
                min(MAX_GRID_ROWS, max(rows + GRID_PADDING, marked_rows)),
                min(MAX_GRID_COLUMNS, max(cols + GRID_PADDING, marked_cols)),
            )
            # 合併範圍超出顯示範圍時擴大（不超過上限），讓整個合併格都能呈現
            for _start, end in grid.merges:
                pos = parse_cell_ref(end)
                if pos:
                    grid.row_count = min(MAX_GRID_ROWS, max(grid.row_count, pos[0]))
                    grid.column_count = min(MAX_GRID_COLUMNS, max(grid.column_count, pos[1]))
            return SheetData(spreadsheet_id, info.title, info.sheets, sheet, grid, metadata)

        return self._with_token(user, "read", run)

    # ---- 取代標註（design D7） ----
    def replace_annotations(self, user, spreadsheet_id: str, sheet_id: int, entries: list[MetadataEntry]):
        self._with_token(
            user, "write", lambda token: self.gateway.replace_metadata(token, spreadsheet_id, sheet_id, entries)
        )

    # ---- 給寫回（design D12） ----
    def locate_answer_cells(
        self, user, spreadsheet_id: str, sheet_id: int, slots: list[tuple[str, int]]
    ) -> list[codec.SlotLocation]:
        def run(token):
            info = self.gateway.get_spreadsheet(token, spreadsheet_id)
            if not any(s.sheet_id == sheet_id for s in info.sheets):
                raise SheetsError("SHEET_TAB_NOT_FOUND", details={"sheets": info.sheets})
            return self.gateway.search_metadata(token, spreadsheet_id, sheet_id)

        return codec.locate(self._with_token(user, "read", run), slots)

    def write_cells(self, user, spreadsheet_id: str, sheet_id: int, updates: list[tuple[str, str]]) -> None:
        if not updates:
            return
        if any(not is_valid_cell_ref(cell) or not isinstance(value, str) for cell, value in updates):
            raise SheetsError("CELL_REF_INVALID")
        info = self._with_token(user, "read", lambda token: self.gateway.get_spreadsheet(token, spreadsheet_id))
        sheet = next((s for s in info.sheets if s.sheet_id == sheet_id), None)
        if sheet is None:
            raise SheetsError("SHEET_TAB_NOT_FOUND", details={"sheets": info.sheets})
        self._with_token(
            user, "write", lambda token: self.gateway.update_values(token, spreadsheet_id, sheet.title, updates)
        )
