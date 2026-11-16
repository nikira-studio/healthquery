from __future__ import annotations

import hashlib
import hmac
import os
import re

from fastapi import Header, HTTPException, status
from fastapi import Request

from app_settings import get_settings
from services.browser_auth import session_is_valid


def _extract_token(header_value: str) -> str:
    if not header_value:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authorization header",
        )
    if header_value.lower().startswith("bearer "):
        return header_value.split(" ", 1)[1].strip()
    return header_value.strip()


def _require_token(provided: str, expected: str, token_kind: str) -> None:
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid {token_kind} token",
        )


def _alternate_header_name() -> str | None:
    name = os.getenv("HEALTHQUERY_AUTH_HEADER", "").strip()
    return name or None


_SIGNATURE_RE = re.compile(r"^sha256=([0-9a-fA-F]{64})$")


def _token_matches(provided: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def _signature_valid(header_value: str, body: bytes, token: str) -> bool:
    """Companion-app signing: X-Signature: sha256=<hex HMAC-SHA256(key=token text, message=raw body)>."""
    match = _SIGNATURE_RE.match(header_value.strip())
    key = token.strip().encode("utf-8")
    if not match or not key:
        return False
    expected = hmac.new(key, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(match.group(1).lower().encode("ascii"), expected.encode("ascii"))


async def require_ingest_auth(
    request: Request,
    authorization: str = Header(default=""),
) -> None:
    """Accept the request when ANY presented credential proves the ingest token.

    Each path (X-Signature over the raw body, Authorization, the alternate header) needs the secret,
    so a stale or wrong credential from another path cannot lock out a correct one. 401 otherwise.
    """
    settings = get_settings()
    token = settings.ingest_token
    presented = False

    signature = request.headers.get("x-signature", "") if request is not None else ""
    if signature:
        presented = True
        if _signature_valid(signature, await request.body(), token):
            return

    if authorization:
        presented = True
        if _token_matches(_extract_token(authorization), token):
            return

    header_name = _alternate_header_name()
    if header_name and request is not None:
        provided = request.headers.get(header_name, "")
        if provided:
            presented = True
            if _token_matches(_extract_token(provided), token):
                return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid ingest token" if presented else "Missing Authorization header",
    )


async def require_read_auth(request: Request, authorization: str = Header(default="")) -> None:
    if await session_is_valid(request):
        return
    settings = get_settings()
    _require_token(_extract_token(authorization), settings.read_token, "read")
