"""Credential encryption at rest (Fernet: AES-128-CBC + HMAC-SHA256).

The key is derived from CODEPILOT_SECRET_KEY with HKDF. Rotating the secret key makes
stored credentials undecryptable by design; owners then re-enter them.
"""

from __future__ import annotations

import base64
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from codepilot.config import get_settings


@lru_cache
def _fernet() -> Fernet:
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"codepilot-credentials-v1", info=b"fernet").derive(
        get_settings().secret_key.encode("utf-8")
    )
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(plaintext: str) -> bytes:
    return _fernet().encrypt(plaintext.encode("utf-8"))


def decrypt(ciphertext: bytes) -> str:
    try:
        return _fernet().decrypt(ciphertext).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("credential cannot be decrypted with the current secret key") from exc
