"""HTTP 轉接器：OAuthClient 與 SheetsGateway 的請求與回應解析（task 2.5）。

以替換的 `_open` 回放虛構的 JSON 回應，檢查請求網址、`fields`、標頭、逾時與解析結果。不連網。
"""

import hashlib
import base64
import io
import json
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

from django.test import SimpleTestCase

from google_sheets import http
from google_sheets.gateway import MetadataEntry, SheetsGateway
from google_sheets.http import GoogleHttpError
from google_sheets.oauth import OAuthClient, pkce_pair

SID = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Recorder:
    """依序回放回應，並記下每個請求。"""

    def __init__(self, *bodies):
        self.bodies = list(bodies)
        self.requests = []

    def __call__(self, request, timeout):
        assert timeout == 15
        self.requests.append(request)
        return _Response(json.dumps(self.bodies.pop(0)).encode())

    def query(self, i=0):
        return parse_qs(urlsplit(self.requests[i].full_url).query)

    def json(self, i=0):
        return json.loads(self.requests[i].data)

    def form(self, i=0):
        return parse_qs(self.requests[i].data.decode())


class OAuthClientTests(SimpleTestCase):
    def setUp(self):
        self.client = OAuthClient("cid.apps.googleusercontent.com", "client-secret-for-test")

    def test_auth_url(self):
        verifier, challenge = pkce_pair()
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(challenge, expected)
        url = self.client.build_auth_url(state="st", code_challenge=challenge, redirect_uri="http://localhost:8000/teacher/google/callback/")
        parts = urlsplit(url)
        q = parse_qs(parts.query)
        self.assertEqual(parts.netloc, "accounts.google.com")
        self.assertEqual(q["scope"], ["openid email https://www.googleapis.com/auth/spreadsheets"])
        self.assertEqual(q["access_type"], ["offline"])
        self.assertEqual(q["prompt"], ["consent"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["state"], ["st"])
        self.assertEqual(q["redirect_uri"], ["http://localhost:8000/teacher/google/callback/"])
        self.assertNotIn("client-secret-for-test", url)

    def test_exchange_refresh_revoke_email(self):
        rec = Recorder(
            {"access_token": "a1", "refresh_token": "r1", "scope": "openid email", "expires_in": 3599},
            {"access_token": "a2", "expires_in": 3599},
            {},
            {"email": "teacher@example.com"},
        )
        with mock.patch.object(http, "_open", rec):
            tokens = self.client.exchange_code("code1", "verifier1", "http://localhost:8000/teacher/google/callback/")
            refreshed = self.client.refresh("r1")
            self.client.revoke("r1")
            email = self.client.fetch_email("a2")
        self.assertEqual((tokens.access_token, tokens.refresh_token, tokens.expires_in), ("a1", "r1", 3599))
        self.assertFalse(tokens.has_spreadsheets_scope)
        self.assertIsNone(refreshed.refresh_token)
        self.assertEqual(email, "teacher@example.com")
        self.assertEqual(rec.form(0)["grant_type"], ["authorization_code"])
        self.assertEqual(rec.form(0)["code_verifier"], ["verifier1"])
        self.assertEqual(rec.form(1)["grant_type"], ["refresh_token"])
        self.assertEqual(rec.requests[2].full_url, "https://oauth2.googleapis.com/revoke")
        self.assertEqual(rec.requests[3].get_header("Authorization"), "Bearer a2")
        self.assertNotIn("a1", repr(tokens))

    def test_bad_token_response(self):
        with mock.patch.object(http, "_open", Recorder({"token_type": "Bearer"})):
            with self.assertRaises(GoogleHttpError):
                self.client.refresh("r1")


class SheetsGatewayTests(SimpleTestCase):
    def setUp(self):
        self.gw = SheetsGateway()

    def test_get_spreadsheet_sorts_tabs(self):
        rec = Recorder(
            {
                "properties": {"title": "學習單測試"},
                "sheets": [
                    {"properties": {"sheetId": 7, "title": "備用", "index": 1}},
                    {"properties": {"sheetId": 0, "title": "學習單", "index": 0}},
                ],
            }
        )
        with mock.patch.object(http, "_open", rec):
            info = self.gw.get_spreadsheet("tok", SID)
        self.assertEqual(info.title, "學習單測試")
        self.assertEqual([(s.sheet_id, s.title) for s in info.sheets], [(0, "學習單"), (7, "備用")])
        self.assertEqual(rec.query()["fields"], ["properties.title,sheets.properties(sheetId,title,index)"])
        self.assertEqual(rec.requests[0].get_header("Authorization"), "Bearer tok")

    def test_used_range(self):
        rec = Recorder({"values": [["", "標題"], [], ["", "", "", "x", ""], ["", ""]]})
        with mock.patch.object(http, "_open", rec):
            self.assertEqual(self.gw.get_used_range("tok", SID, "學習單"), (3, 4))
        self.assertIn(unquote("/values/'學習單'"), unquote(rec.requests[0].full_url))
        with mock.patch.object(http, "_open", Recorder({})):
            self.assertEqual(self.gw.get_used_range("tok", SID, "空白"), (0, 0))

    def test_get_grid(self):
        rec = Recorder(
            {
                "sheets": [
                    {
                        "merges": [
                            {"startRowIndex": 4, "endRowIndex": 5, "startColumnIndex": 2, "endColumnIndex": 6},
                            {"startRowIndex": 40, "endRowIndex": 41, "startColumnIndex": 0, "endColumnIndex": 2},
                        ],
                        "data": [
                            {
                                "rowMetadata": [{}, {}, {"hiddenByUser": True}, {"hiddenByFilter": True}],
                                "columnMetadata": [{}, {"hiddenByUser": True}],
                                "rowData": [
                                    {"values": [{"formattedValue": "A1 文字"}]},
                                    {},
                                    {"values": [{}, {"formattedValue": "#REF!", "effectiveValue": {"errorValue": {"type": "REF"}}}]},
                                ],
                            }
                        ],
                    }
                ]
            }
        )
        with mock.patch.object(http, "_open", rec):
            grid = self.gw.get_grid("tok", SID, "學習單", 17, 10)
        q = rec.query()
        self.assertEqual(q["ranges"], ["'學習單'!A1:J17"])
        self.assertEqual(q["includeGridData"], ["true"])
        self.assertIn("effectiveValue(errorValue)", q["fields"][0])
        self.assertEqual(grid.cells, {"A1": ("A1 文字", False), "B3": ("#REF!", True)})
        self.assertEqual(grid.merges, [("C5", "F5")])
        self.assertEqual(grid.hidden_rows, [3, 4])
        self.assertEqual(grid.hidden_columns, [2])

    def test_metadata_search_and_replace(self):
        rec = Recorder(
            {
                "matchedDeveloperMetadata": [
                    {"developerMetadata": {"metadataKey": "qimport.set", "metadataValue": "{}", "location": {"locationType": "SHEET", "sheetId": 0}}},
                    {"developerMetadata": {"metadataKey": "qimport.row", "metadataValue": "[]", "location": {"locationType": "ROW", "dimensionRange": {"sheetId": 0, "startIndex": 4}}}},
                    {"developerMetadata": {"metadataKey": "other.key", "metadataValue": "x", "location": {"locationType": "SHEET", "sheetId": 0}}},
                ]
            },
            {},
        )
        with mock.patch.object(http, "_open", rec):
            entries = self.gw.search_metadata("tok", SID, 0)
            self.gw.replace_metadata("tok", SID, 0, [MetadataEntry("qimport.col", '{"c":"ab12cd"}', "COLUMN", 0, 6)])
        self.assertEqual(
            entries,
            [MetadataEntry("qimport.set", "{}", "SHEET", 0), MetadataEntry("qimport.row", "[]", "ROW", 0, 4)],
        )
        filters = rec.json(0)["dataFilters"]
        self.assertEqual([f["developerMetadataLookup"]["metadataKey"] for f in filters], ["qimport.set", "qimport.row", "qimport.col"])
        requests = rec.json(1)["requests"]
        self.assertEqual(len(requests), 4)
        self.assertIn("deleteDeveloperMetadata", requests[0])
        created = requests[3]["createDeveloperMetadata"]["developerMetadata"]
        self.assertEqual(created["visibility"], "PROJECT")
        self.assertEqual(
            created["location"],
            {"dimensionRange": {"sheetId": 0, "dimension": "COLUMNS", "startIndex": 6, "endIndex": 7}},
        )
        self.assertTrue(rec.requests[1].full_url.endswith(":batchUpdate"))

    def test_update_values(self):
        rec = Recorder({})
        with mock.patch.object(http, "_open", rec):
            self.gw.update_values("tok", SID, "學習單", [("G7", "答案一"), ("H9", "=1+1")])
        body = rec.json()
        self.assertEqual(body["valueInputOption"], "RAW")
        self.assertEqual(body["data"][0], {"range": "'學習單'!G7", "values": [["答案一"]]})
