"""Bearer token auth for the phone upload endpoint."""

from __future__ import annotations

import secrets

from fastapi import HTTPException, Request

from ..config import get_settings

BEARER_PREFIX = "Bearer "


def verify_upload_api_key(request: Request) -> None:
    """Validate Authorization: Bearer {UPLOAD_API_KEY}."""
    expected = get_settings().upload_api_key
    if not expected:
        raise HTTPException(status_code=503, detail="Upload endpoint not configured")

    auth = request.headers.get("Authorization", "")
    if not auth.startswith(BEARER_PREFIX):
        raise HTTPException(status_code=401, detail="Missing Bearer token")

    token = auth[len(BEARER_PREFIX) :]
    if not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid upload API key")
