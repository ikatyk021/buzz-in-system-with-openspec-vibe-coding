"""串接層的基礎元件：TokenCipher、HTTP 工具與錯誤對應、連結解析、A1 工具（tasks 2.1～2.4）。"""

import io
import json
import secrets
import socket
import urllib.error
from unittest import mock

from django.test import SimpleTestCase, override_settings

from google_sheets import http
from google_sheets.crypto import TokenCipher, TokenDecryptError
from google_sheets.errors import SheetsError, map_google_error
from google_sheets.grid import (
    GridSnapshot,
    col_to_letters,
    letters_to_col,
    parse_cell_ref,
    quote_sheet,
    to_cell_ref,
)
from google_sheets.http import GoogleHttpError, NetworkDisabledError, google_request
from google_sheets.links import parse_sheet_link

SHEET_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"


class TokenCipherTests(SimpleTestCase):
    def test_round_trip_and_random_nonce(self):
        cipher = TokenCipher()
        plain = "fake-refresh-" + secrets.token_urlsafe(20)
        first, second = cipher.encrypt(plain), cipher.encrypt(plain)
        self.assertNotEqual(first, second)
        self.assertNotIn(plain, first)
        self.assertEqual(cipher.decrypt(first), plain)
        self.assertTrue(first.startswith("v1."))

    def test_tampered_or_other_key_fails(self):
        cipher = TokenCipher()
        sealed = cipher.encrypt("secret-value")
        prefix, nonce, body = sealed.split(".")
        tampered = f"{prefix}.{nonce}.{body[:-4]}AAAA"
        with self.assertRaises(TokenDecryptError):
            cipher.decrypt(tampered)
        with self.assertRaises(TokenDecryptError):
            TokenCipher(secrets.token_bytes(32)).decrypt(sealed)
        with self.assertRaises(TokenDecryptError):
            cipher.decrypt("not-a-token")


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class HttpTests(SimpleTestCase):
    def test_network_is_blocked_in_tests(self):
        with self.assertRaises(NetworkDisabledError):
            google_request("GET", "https://sheets.googleapis.com/v4/spreadsheets/x")

    def test_request_shape_and_timeout(self):
        seen = {}

        def opener(request, timeout):
            seen["url"] = request.full_url
            seen["timeout"] = timeout
            seen["auth"] = request.get_header("Authorization")
            seen["body"] = json.loads(request.data)
            return _Response(b'{"ok": true}')

        with mock.patch.object(http, "_open", opener):
            body = google_request("POST", "https://x.test/api", token="tok", query={"a": "b c"}, json_body={"k": 1})
        self.assertEqual(body, {"ok": True})
        self.assertEqual(seen["timeout"], 15)
        self.assertEqual(seen["url"], "https://x.test/api?a=b+c")
        self.assertEqual(seen["auth"], "Bearer tok")
        self.assertEqual(seen["body"], {"k": 1})

    def _raise(self, exc):
        def opener(request, timeout):
            raise exc

        return mock.patch.object(http, "_open", opener)

    def http_error(self, status, body):
        return urllib.error.HTTPError("https://x.test", status, "err", {}, io.BytesIO(json.dumps(body).encode()))

    def test_errors(self):
        cases = [
            (self.http_error(403, {"error": {"status": "PERMISSION_DENIED", "message": "原文"}}), 403, "PERMISSION_DENIED"),
            (self.http_error(400, {"error": "invalid_grant"}), 400, "invalid_grant"),
            (socket.timeout("timed out"), 0, "TIMEOUT"),
            (urllib.error.URLError(socket.timeout()), 0, "TIMEOUT"),
            (urllib.error.URLError("refused"), 0, "NETWORK"),
        ]
        for exc, status, reason in cases:
            with self._raise(exc), self.assertRaises(GoogleHttpError) as ctx:
                google_request("GET", "https://x.test")
            self.assertEqual((ctx.exception.status, ctx.exception.reason), (status, reason))
            self.assertNotIn("原文", str(ctx.exception))

    def test_error_mapping_matches_spec_table(self):
        cases = [
            (GoogleHttpError(401, "UNAUTHENTICATED"), "read", "GOOGLE_AUTH_EXPIRED", "Google 帳號授權已失效"),
            (GoogleHttpError(400, "invalid_grant"), "read", "GOOGLE_AUTH_EXPIRED", "Google 帳號授權已失效"),
            (GoogleHttpError(403, "PERMISSION_DENIED"), "read", "SHEET_FORBIDDEN", "沒有這份試算表的檢視權限"),
            (GoogleHttpError(403, "PERMISSION_DENIED"), "write", "SHEET_NO_EDIT_PERMISSION", "編輯權限，無法保存標註"),
            (GoogleHttpError(404, "NOT_FOUND"), "read", "SHEET_NOT_FOUND", "找不到這份試算表"),
            (GoogleHttpError(429, "RESOURCE_EXHAUSTED"), "read", "GOOGLE_RATE_LIMITED", "暫時無法連線到 Google 試算表"),
            (GoogleHttpError(400, "FAILED_PRECONDITION"), "read", "SHEET_NOT_NATIVE", "可能是上傳的 Excel 檔"),
            (GoogleHttpError(500, "INTERNAL"), "read", "GOOGLE_UNAVAILABLE", "暫時無法連線到 Google 試算表"),
            (GoogleHttpError(0, "TIMEOUT"), "write", "GOOGLE_UNAVAILABLE", "暫時無法連線到 Google 試算表"),
            (ValueError("boom"), "read", "GOOGLE_UNAVAILABLE", "暫時無法連線到 Google 試算表"),
        ]
        for err, phase, code, text in cases:
            mapped = map_google_error(err, phase)
            self.assertEqual(mapped.code, code)
            self.assertIn(text, mapped.error.message)
            self.assertTrue(mapped.error.hint)
        self.assertEqual(map_google_error(GoogleHttpError(429, "x"), "read").error.hint, "Google 使用量暫時超過上限，請稍後再試")


class SheetLinkTests(SimpleTestCase):
    def test_accepts_sheet_links(self):
        base = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}"
        cases = [
            (base, None),
            (base + "/edit?usp=sharing", None),
            (base + "/edit?gid=123#gid=123", 123),
            (base + "/edit#gid=0", 0),
            (f"https://docs.google.com/spreadsheets/u/1/d/{SHEET_ID}/edit", None),
            ("  " + base + "/edit#gid=99  ", 99),
        ]
        for link, gid in cases:
            parsed = parse_sheet_link(link)
            self.assertEqual(parsed.spreadsheet_id, SHEET_ID, link)
            self.assertEqual(parsed.gid, gid, link)

    def test_rejects_other_links(self):
        for link in [
            "",
            "   ",
            None,
            "https://example.com/spreadsheets/d/" + SHEET_ID,
            "http://docs.google.com/spreadsheets/d/" + SHEET_ID,
            "https://docs.google.com/document/d/" + SHEET_ID,
            "https://docs.google.com/spreadsheets/d/short",
            "https://docs.google.com:8443/spreadsheets/d/" + SHEET_ID,
            "https://docs.google.com/spreadsheets/d/" + SHEET_ID + "?x=" + "a" * 2000,
        ]:
            with self.assertRaises(SheetsError) as ctx:
                parse_sheet_link(link)
            self.assertEqual(ctx.exception.code, "SHEET_LINK_INVALID", link)
            self.assertEqual(ctx.exception.error.message, "請貼上 Google 試算表連結")
            self.assertEqual(ctx.exception.error.hint, "例如 https://docs.google.com/spreadsheets/d/…")

    def test_bad_gid(self):
        with self.assertRaises(SheetsError) as ctx:
            parse_sheet_link(f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit#gid=abc")
        self.assertEqual(ctx.exception.code, "SHEET_GID_INVALID")
        self.assertEqual(ctx.exception.error.message, "連結中的分頁編號（gid）格式不正確")


class GridTests(SimpleTestCase):
    def test_a1(self):
        self.assertEqual(col_to_letters(1), "A")
        self.assertEqual(col_to_letters(27), "AA")
        self.assertEqual(col_to_letters(52), "AZ")
        self.assertEqual(letters_to_col("AZ"), 52)
        self.assertEqual(to_cell_ref(5, 7), "G5")
        self.assertEqual(parse_cell_ref("AZ500"), (500, 52))
        for bad in ("g5", "G0", "A", "5", "AAA1", "G1000", None, 5):
            self.assertIsNone(parse_cell_ref(bad))
        self.assertEqual(quote_sheet("老師's 表"), "'老師''s 表'")

    def test_merge_normalization_and_json(self):
        grid = GridSnapshot(15, 10, {"C5": ("題目", False)}, [("C5", "F5"), ("G5", "H6")], [3], [2])
        self.assertEqual(grid.normalize("E5"), "C5")
        self.assertEqual(grid.normalize("H6"), "G5")
        self.assertEqual(grid.normalize("A1"), "A1")
        self.assertEqual(grid.cell_at("F5"), ("題目", False))
        self.assertTrue(grid.is_hidden("A3"))
        self.assertTrue(grid.is_hidden("B9"))
        self.assertFalse(grid.contains("K1"))
        self.assertEqual(GridSnapshot.from_json(json.loads(json.dumps(grid.to_json()))), grid)


@override_settings(GOOGLE_ALLOW_NETWORK=False)
class NoAccidentalNetworkTests(SimpleTestCase):
    def test_gateway_without_fake_fails_fast(self):
        from google_sheets.gateway import SheetsGateway

        with self.assertRaises(NetworkDisabledError):
            SheetsGateway().get_spreadsheet("token", SHEET_ID)
