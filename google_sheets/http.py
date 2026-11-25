"""呼叫 Google 的 HTTP 工具（design D5）：Python 內建 urllib、每次 15 秒等待上限。

非 2xx、逾時或網路錯誤一律丟出 `GoogleHttpError(status, reason)`；Google 的錯誤原文只用來判斷
錯誤種類（`reason`），不保存、不記錄、不回傳畫面。

測試設定 `GOOGLE_ALLOW_NETWORK = False`：若沒有以替身取代 `_open` 就真的要連線，會直接丟出例外
（design D16），確保自動化測試絕不連網。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

GOOGLE_TIMEOUT_SECONDS = 15


class GoogleHttpError(Exception):
    """Google 回應非 2xx（status 為 HTTP 狀態碼），或逾時、網路錯誤（status 為 0）。"""

    def __init__(self, status: int, reason: str):
        super().__init__(f"Google HTTP {status} {reason}")
        self.status = status
        self.reason = reason


class NetworkDisabledError(RuntimeError):
    pass


def _real_open(request: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310（只連 Google 的固定網址）


# HTTP 轉接器測試以替身取代這個函式
_open = _real_open


def _reason_of(body) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, str):  # OAuth：{"error": "invalid_grant"}
            return err
        if isinstance(err, dict) and isinstance(err.get("status"), str):
            return err["status"]  # Sheets：{"error": {"status": "PERMISSION_DENIED"}}
    return "UNKNOWN"


def _parse(raw: bytes):
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def google_request(
    method: str,
    url: str,
    *,
    token: str | None = None,
    query: dict | None = None,
    json_body=None,
    form: dict | None = None,
):
    """送出請求並回傳解析後的 JSON（沒有內容時為 None）。"""
    opener = _open
    if opener is _real_open and not settings.GOOGLE_ALLOW_NETWORK:
        raise NetworkDisabledError("測試中不得連線 Google，請以 FakeGoogle 或替身取代")
    if query:
        url = f"{url}?{urllib.parse.urlencode(query)}"
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener(request, GOOGLE_TIMEOUT_SECONDS) as response:
            return _parse(response.read())
    except urllib.error.HTTPError as exc:
        try:
            body = _parse(exc.read())
        except Exception:  # noqa: BLE001（讀不到錯誤內容時只看狀態碼）
            body = None
        raise GoogleHttpError(exc.code, _reason_of(body)) from None
    except (TimeoutError, socket.timeout):
        raise GoogleHttpError(0, "TIMEOUT") from None
    except urllib.error.URLError as exc:
        reason = "TIMEOUT" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "NETWORK"
        raise GoogleHttpError(0, reason) from None
    except OSError:
        raise GoogleHttpError(0, "NETWORK") from None
