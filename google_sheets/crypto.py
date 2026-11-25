"""加密保存 Google 授權權杖（google-sheets-integration spec「授權的保存與延續」、design D4）。

AES-256-GCM，金鑰來自 `GOOGLE_TOKEN_ENCRYPTION_KEY`（解碼後 32 bytes）。每筆密文帶獨立的
12-byte nonce，存成 `v1.<nonce base64>.<密文＋tag base64>`。
"""

from __future__ import annotations

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

_PREFIX = "v1"


class TokenDecryptError(Exception):
    """密文被竄改、格式不對，或加密金鑰已更換。訊息不含任何密文或金鑰。"""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.encode("ascii"))


class TokenCipher:
    def __init__(self, key: bytes | None = None):
        key = settings.GOOGLE_TOKEN_ENCRYPTION_KEY if key is None else key
        if len(key) != 32:
            raise ValueError("加密金鑰長度必須為 32 bytes")
        self._aead = AESGCM(key)

    def encrypt(self, plaintext: str) -> str:
        nonce = os.urandom(12)
        sealed = self._aead.encrypt(nonce, plaintext.encode("utf-8"), None)
        return f"{_PREFIX}.{_b64(nonce)}.{_b64(sealed)}"

    def decrypt(self, token: str) -> str:
        try:
            prefix, nonce_text, sealed_text = token.split(".")
            if prefix != _PREFIX:
                raise ValueError
            nonce = _unb64(nonce_text)
            sealed = _unb64(sealed_text)
            return self._aead.decrypt(nonce, sealed, None).decode("utf-8")
        except (ValueError, binascii.Error, InvalidTag, UnicodeDecodeError) as exc:
            raise TokenDecryptError("無法解密已保存的授權") from exc
