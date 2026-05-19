"""X-Broker-API-Originating-Identity parser.

OSB §3.1: the header carries the end-user identity behind a platform-API
call so brokers can authorise on actual user, not just the platform's
service account.

Format: `<platform> <base64-encoded-json>`
Example: `cloudfoundry eyJ1c2VyX2lkIjoiMjY4ZjkzNjItOWZkOC00NDI1LTk3MDgtMmIzNjU5ZTI4MzcyIn0=`
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from fastapi import Header, HTTPException, status


def parse(header_value: str | None) -> dict[str, Any] | None:
    if not header_value:
        return None
    parts = header_value.split(" ", 1)
    if len(parts) != 2:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="X-Broker-API-Originating-Identity must be '<platform> <base64-json>'",
        )
    platform, payload = parts
    try:
        # Spec is permissive on padding; pad manually.
        padded = payload + "=" * (-len(payload) % 4)
        decoded = base64.b64decode(padded, validate=False)
        body = json.loads(decoded)
    except (binascii.Error, json.JSONDecodeError) as e:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=f"X-Broker-API-Originating-Identity payload is not valid base64-encoded JSON: {e}",
        ) from e
    if not isinstance(body, dict):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="X-Broker-API-Originating-Identity payload must be a JSON object",
        )
    return {"platform": platform, **body}


def from_header(
    raw: str | None = Header(None, alias="X-Broker-API-Originating-Identity"),
) -> dict[str, Any] | None:
    return parse(raw)
