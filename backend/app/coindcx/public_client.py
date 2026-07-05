"""Unauthenticated CoinDCX market data.

Endpoints:
  * https://api.coindcx.com/exchange/v1/markets_details  — market metadata
  * https://api.coindcx.com/exchange/ticker              — 24h tickers
  * https://public.coindcx.com/market_data/candles       — OHLCV
  * https://public.coindcx.com/market_data/orderbook     — depth
"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from .http import request_with_backoff

log = logging.getLogger("coindcx.public")

API_BASE = "https://api.coindcx.com"
PUBLIC_BASE = "https://public.coindcx.com"

# Candle intervals CoinDCX accepts for /market_data/candles
VALID_INTERVALS = {"1m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "1d"}


class PublicClient:
    def __init__(self, timeout: float = 15.0):
        self._client = httpx.AsyncClient(timeout=timeout)
        self._markets_cache: list[dict] | None = None
        self._markets_cache_at: float = 0.0

    async def close(self) -> None:
        await self._client.aclose()

    async def markets_details(self, max_age_sec: float = 600) -> list[dict]:
        """Market metadata. Cached, it rarely changes intraday.

        Each entry includes: ``coindcx_name`` (e.g. PEPEUSDT), ``pair``
        (e.g. B-PEPE_USDT, the key public candle/orderbook endpoints use),
        ``base_currency_short_name``, ``target_currency_short_name`` (quote),
        precision and min-quantity fields.
        """
        now = time.monotonic()
        if self._markets_cache and now - self._markets_cache_at < max_age_sec:
            return self._markets_cache
        resp = await request_with_backoff(
            self._client, "GET", f"{API_BASE}/exchange/v1/markets_details"
        )
        self._markets_cache = resp.json()
        self._markets_cache_at = now
        return self._markets_cache

    async def tickers(self) -> list[dict[str, Any]]:
        """24h tickers for every market: market, change_24_hour, high, low,
        volume (base units), last_price, bid, ask, timestamp."""
        resp = await request_with_backoff(self._client, "GET", f"{API_BASE}/exchange/ticker")
        return resp.json()

    async def candles(self, pair: str, interval: str, limit: int = 100) -> list[dict]:
        """OHLCV candles, returned oldest-first.

        ``pair`` is the ecode pair (e.g. ``B-PEPE_USDT``), not the market
        symbol. Each candle: {time(ms), open, high, low, close, volume}.
        """
        if interval not in VALID_INTERVALS:
            raise ValueError(f"invalid interval {interval!r}")
        resp = await request_with_backoff(
            self._client,
            "GET",
            f"{PUBLIC_BASE}/market_data/candles",
            params={"pair": pair, "interval": interval, "limit": limit},
        )
        data = resp.json()
        if not isinstance(data, list):
            log.warning("unexpected candle payload for %s: %s", pair, data)
            return []
        candles = [
            {
                "time": int(c["time"]),
                "open": float(c["open"]),
                "high": float(c["high"]),
                "low": float(c["low"]),
                "close": float(c["close"]),
                "volume": float(c["volume"]),
            }
            for c in data
        ]
        candles.sort(key=lambda c: c["time"])
        return candles

    async def orderbook(self, pair: str) -> dict[str, dict[str, str]]:
        """Order book as {"bids": {price: qty, ...}, "asks": {...}}."""
        resp = await request_with_backoff(
            self._client,
            "GET",
            f"{PUBLIC_BASE}/market_data/orderbook",
            params={"pair": pair},
        )
        data = resp.json()
        return {"bids": data.get("bids") or {}, "asks": data.get("asks") or {}}
