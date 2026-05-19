"""HTTP Basic auth + Broker-API-Version header — both mandated by OSB §3."""

from __future__ import annotations

import os
import secrets

from fastapi import Header, HTTPException, status
from fastapi.security import HTTPBasicCredentials

_BROKER_USER = os.environ.get("OSB_USERNAME", "broker")
_BROKER_PASS = os.environ.get("OSB_PASSWORD", "broker")

# OSB clients send X-Broker-API-Version: 2.16 (or whatever version they target).
# We accept any 2.x; rejecting 1.x is required.
SUPPORTED_MAJOR = "2"


def check_credentials(creds: HTTPBasicCredentials) -> None:
    ok_user = secrets.compare_digest(creds.username, _BROKER_USER)
    ok_pass = secrets.compare_digest(creds.password, _BROKER_PASS)
    if not (ok_user and ok_pass):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            headers={"WWW-Authenticate": "Basic"})


def check_api_version(version: str | None = Header(None, alias="X-Broker-API-Version")) -> None:
    if version is None:
        raise HTTPException(status.HTTP_412_PRECONDITION_FAILED,
                            detail="X-Broker-API-Version header is required")
    major = version.split(".", 1)[0]
    if major != SUPPORTED_MAJOR:
        raise HTTPException(status.HTTP_412_PRECONDITION_FAILED,
                            detail=f"unsupported broker API version: {version}")
