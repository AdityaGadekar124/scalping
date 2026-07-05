"""Dashboard auth: a single bearer secret from .env.

Every REST call must send ``Authorization: Bearer <DASHBOARD_AUTH_SECRET>``;
the WebSocket passes the same value as ``?token=``.
"""
from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, status

from ..config import settings


def _check(token: str) -> bool:
    secret = settings.dashboard_auth_secret
    return bool(secret) and hmac.compare_digest(token, secret)


async def require_auth(authorization: str = Header(default="")) -> None:
    if not settings.dashboard_auth_secret:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "DASHBOARD_AUTH_SECRET is not set in .env — refusing to serve",
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not _check(token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid dashboard token")


def check_ws_token(token: str) -> bool:
    return _check(token)
