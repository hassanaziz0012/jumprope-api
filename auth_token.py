from typing import Optional

from fastapi import Header, HTTPException


def get_sync_token(
    authorization: Optional[str] = Header(None),
    sync_token: Optional[str] = None,
) -> str:
    """Reads the sync token from `Authorization: Bearer <token>`.

    The `sync_token` query parameter is still accepted for app versions 3.0.0 and
    3.0.1, which have no other way to send it.
    """
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return token.strip()
    if sync_token:
        return sync_token
    raise HTTPException(status_code=401, detail="Missing sync token")
