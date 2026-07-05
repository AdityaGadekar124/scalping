"""Authenticated CoinDCX endpoints (HMAC-SHA256 signed).

Every request POSTs a JSON body containing a millisecond ``timestamp``;
the signature is HMAC-SHA256(secret, raw_json_body) sent with headers
``X-AUTH-APIKEY`` / ``X-AUTH-SIGNATURE``.

Used only in LIVE mode (and for real balance reads). Paper mode never
touches this module.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

from .http import request_with_backoff

log = logging.getLogger("coindcx.private")

API_BASE = "https://api.coindcx.com"


class CoinDCXAuthError(RuntimeError):
    pass


class PrivateClient:
    def __init__(self, api_key: str, api_secret: str, timeout: float = 15.0):
        if not api_key or not api_secret:
            raise CoinDCXAuthError(
                "COINDCX_API_KEY / COINDCX_API_SECRET missing — required for live mode"
            )
        self._key = api_key
        self._secret = api_secret.encode()
        self._client = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        await self._client.aclose()

    def _sign(self, body: dict) -> tuple[bytes, dict[str, str]]:
        raw = json.dumps(body, separators=(",", ":")).encode()
        signature = hmac.new(self._secret, raw, hashlib.sha256).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "X-AUTH-APIKEY": self._key,
            "X-AUTH-SIGNATURE": signature,
        }
        return raw, headers

    async def _post(self, path: str, body: dict | None = None) -> Any:
        body = dict(body or {})
        body["timestamp"] = int(time.time() * 1000)
        raw, headers = self._sign(body)
        resp = await request_with_backoff(
            self._client, "POST", f"{API_BASE}{path}", content=raw, headers=headers
        )
        return resp.json()

    # --- Account ---

    async def balances(self) -> list[dict]:
        """[{currency, balance, locked_balance}, ...]"""
        return await self._post("/exchange/v1/users/balances")

    # --- Orders ---

    async def create_order(
        self,
        market: str,
        side: str,               # "buy" | "sell"
        order_type: str,          # "market_order" | "limit_order"
        total_quantity: float,
        price_per_unit: float | None = None,
        client_order_id: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {
            "market": market,
            "side": side,
            "order_type": order_type,
            "total_quantity": total_quantity,
        }
        if order_type == "limit_order":
            if price_per_unit is None:
                raise ValueError("limit_order requires price_per_unit")
            body["price_per_unit"] = price_per_unit
        if client_order_id:
            # Idempotency: retrying with the same id will not double-place.
            body["client_order_id"] = client_order_id
        result = await self._post("/exchange/v1/orders/create", body)
        log.info("order create %s %s qty=%s -> %s", side, market, total_quantity, result)
        return result

    async def order_status(self, order_id: str | None = None,
                           client_order_id: str | None = None) -> dict:
        body: dict[str, Any] = {}
        if order_id:
            body["id"] = order_id
        elif client_order_id:
            body["client_order_id"] = client_order_id
        else:
            raise ValueError("order_id or client_order_id required")
        return await self._post("/exchange/v1/orders/status", body)

    async def cancel_order(self, order_id: str) -> dict:
        return await self._post("/exchange/v1/orders/cancel", {"id": order_id})

    async def active_orders(self, market: str | None = None) -> Any:
        body = {"market": market} if market else {}
        return await self._post("/exchange/v1/orders/active_orders", body)

    async def trade_history(self, limit: int = 100) -> list[dict]:
        return await self._post("/exchange/v1/orders/trade_history", {"limit": limit})
