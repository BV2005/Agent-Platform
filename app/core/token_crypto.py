"""Encryption of stored third-party tokens (Sign in with ChatGPT) with TOKEN_ENCRYPTION_KEY."""

from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class TokenDecryptionError(Exception):
    """A stored token cannot be decrypted: TOKEN_ENCRYPTION_KEY changed since it was saved."""


class TokenCipher:
    def __init__(self, key: str) -> None:
        # Raises ValueError for anything that is not a Fernet key (32 url-safe base64 bytes).
        self._fernet = Fernet(key.strip().encode())

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except InvalidToken as exc:
            raise TokenDecryptionError("stored token cannot be decrypted") from exc


@lru_cache
def get_token_cipher() -> TokenCipher | None:
    """The configured cipher, or None when TOKEN_ENCRYPTION_KEY is unset or not a valid key."""
    key = (get_settings().token_encryption_key or "").strip()
    if not key:
        return None
    try:
        return TokenCipher(key)
    except ValueError:
        return None
