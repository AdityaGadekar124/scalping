"""MarketDataService: cached access to CoinDCX public data.

Short-TTL caches keep the scanner + signal engine + position monitor from
hammering the public API; everything degrades gracefully to stale data on
transient errors.
"""
from __future__ import annotations

import logging
import time

from ..coindcx.public_client import PublicClient

log = logging.getLogger("market_data")


class MarketDataService:
    def __init__(self, client: PublicClient):
        self.client = client
        self._candle_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}
        self._ticker_cache: tuple[float, list[dict]] | None = None
        self._orderbook_cache: dict[str, tuple[float, dict]] = {}

    async def tickers(self, max_age: float = 10.0) -> list[dict]:
        now = time.monotonic()
        if self._ticker_cache and now - self._ticker_cache[0] < max_age:
            return self._ticker_cache[1]
        try:
            data = await self.client.tickers()
            self._ticker_cache = (now, data)
            return data
        except Exception as exc:
            log.warning("ticker fetch failed (%s); serving stale", exc)
            if self._ticker_cache:
                return self._ticker_cache[1]
            raise

    async def candles(self, pair: str, interval: str, limit: int = 120,
                      max_age: float = 5.0) -> list[dict]:
        key = (pair, interval)
        now = time.monotonic()
        cached = self._candle_cache.get(key)
        if cached and now - cached[0] < max_age:
            return cached[1]
        try:
            data = await self.client.candles(pair, interval, limit)
            self._candle_cache[key] = (now, data)
            return data
        except Exception as exc:
            log.warning("candle fetch %s %s failed (%s); serving stale", pair, interval, exc)
            if cached:
                return cached[1]
            raise

    async def orderbook(self, pair: str, max_age: float = 5.0) -> dict:
        now = time.monotonic()
        cached = self._orderbook_cache.get(pair)
        if cached and now - cached[0] < max_age:
            return cached[1]
        try:
            data = await self.client.orderbook(pair)
            self._orderbook_cache[pair] = (now, data)
            return data
        except Exception as exc:
            log.warning("orderbook fetch %s failed (%s); serving stale", pair, exc)
            if cached:
                return cached[1]
            raise

    async def last_price(self, pair: str) -> float | None:
        """Latest 1m close — used as the mark price for paper fills and
        position monitoring."""
        candles = await self.candles(pair, "1m", limit=2, max_age=2.0)
        return candles[-1]["close"] if candles else None
