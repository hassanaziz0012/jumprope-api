"""Encryption of stored AI provider keys, and removal of sync tokens from data."""
import json
import logging
import os

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import String
from sqlalchemy.types import TypeDecorator

ENCRYPTED_PREFIX = "enc:v1:"


def _fernet() -> Fernet:
    key = os.environ.get("API_KEY_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("API_KEY_ENCRYPTION_KEY is not set")
    return Fernet(key.strip())


def encrypt(value: str) -> str:
    return ENCRYPTED_PREFIX + _fernet().encrypt(value.encode()).decode()


class EncryptedString(TypeDecorator):
    """A string column that is encrypted in the database and plain in Python.

    Rows written before encryption was added have no prefix and are read as-is.
    """

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if not value:
            return value
        if not os.environ.get("API_KEY_ENCRYPTION_KEY"):
            # A deployment without the key keeps working, but says so loudly
            logging.getLogger().warning("API_KEY_ENCRYPTION_KEY is not set: storing an API key unencrypted")
            return value
        return encrypt(value)

    def process_result_value(self, value, dialect):
        if not value or not value.startswith(ENCRYPTED_PREFIX):
            return value
        try:
            return _fernet().decrypt(value[len(ENCRYPTED_PREFIX):].encode()).decode()
        except (InvalidToken, RuntimeError, ValueError):
            logging.getLogger().error("Could not decrypt a stored API key")
            return None


def scrub(data, sync_token: str):
    """Returns a copy of JSON-like data without the user's sync token.

    Older tool results carried the token, so it has to be removed before stored
    history is returned to a client or sent to an AI provider.
    """
    if isinstance(data, dict):
        return {k: scrub(v, sync_token) for k, v in data.items() if k != "user_sync_token"}
    if isinstance(data, list):
        return [scrub(v, sync_token) for v in data]
    if isinstance(data, str) and sync_token:
        return data.replace(sync_token, "[redacted]")
    return data
