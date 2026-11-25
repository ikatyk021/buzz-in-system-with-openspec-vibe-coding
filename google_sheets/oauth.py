"""Google OAuth 2.0 授權碼流程＋PKCE（google-sheets-integration spec、design D3；SpecKit research R1）。

只用到 4 個端點：授權頁、token、撤銷、userinfo。不引入 Google 官方套件。
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlencode

from .http import GoogleHttpError, google_request

SPREADSHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
OAUTH_SCOPES = ("openid", "email", SPREADSHEETS_SCOPE)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


@dataclass(frozen=True)
class TokenSet:
    access_token: str = field(repr=False)
    # 交換授權碼時一定有；延續時 Google 不一定回傳
    refresh_token: str | None = field(repr=False)
    scope: str
    expires_in: int

    @property
    def has_spreadsheets_scope(self) -> bool:
        return SPREADSHEETS_SCOPE in self.scope.split()


def pkce_pair() -> tuple[str, str]:
    """回傳 (code_verifier, S256 code_challenge)。"""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _token_set(body) -> TokenSet:
    body = body if isinstance(body, dict) else {}
    access = body.get("access_token")
    if not isinstance(access, str) or not access:
        raise GoogleHttpError(502, "INVALID_TOKEN_RESPONSE")
    refresh = body.get("refresh_token")
    expires = body.get("expires_in")
    return TokenSet(
        access_token=access,
        refresh_token=refresh if isinstance(refresh, str) and refresh else None,
        scope=body.get("scope") if isinstance(body.get("scope"), str) else "",
        expires_in=expires if isinstance(expires, int) else 3600,
    )


class OAuthClient:
    def __init__(self, client_id: str, client_secret: str):
        self._client_id = client_id
        self._client_secret = client_secret

    def build_auth_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        params = {
            "client_id": self._client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(OAUTH_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    def exchange_code(self, code: str, code_verifier: str, redirect_uri: str) -> TokenSet:
        body = google_request(
            "POST",
            TOKEN_URL,
            form={
                "code": code,
                "code_verifier": code_verifier,
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        return _token_set(body)

    def refresh(self, refresh_token: str) -> TokenSet:
        body = google_request(
            "POST",
            TOKEN_URL,
            form={
                "refresh_token": refresh_token,
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "grant_type": "refresh_token",
            },
        )
        return _token_set(body)

    def revoke(self, token: str) -> None:
        google_request("POST", REVOKE_URL, form={"token": token})

    def fetch_email(self, access_token: str) -> str:
        body = google_request("GET", USERINFO_URL, token=access_token)
        email = body.get("email") if isinstance(body, dict) else None
        if not isinstance(email, str) or not email:
            raise GoogleHttpError(502, "INVALID_USERINFO_RESPONSE")
        return email[:320]
