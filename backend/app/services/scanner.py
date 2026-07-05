"""Universe scanner.

Every cycle:
  1. pull all tickers, keep markets in the configured quote currency,
  2. gate on 24h change, 24h quote volume,
  3. for survivors, pull the order book and gate on spread + estimated
     slippage for our target position size,
  4. rank by liquidity score = quote_volume × near-depth ÷ spread.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from ..config import StrategyConfig
from .market_data import MarketDataService

log = logging.getLogger("scanner")

MAX_ORDERBOOK_CHECKS = 25  # only depth-check the best pre-filter survivors


@dataclass
class Candidate:
    market: str                 # e.g. PEPEUSDT
    pair: str                   # e.g. B-PEPE_USDT (public-data key)
    last_price: float
    change_24h: float
    quote_volume: float
    spread_pct: float | None = None
    slippage_pct: float | None = None
    depth_quote_1pct: float = 0.0
    liquidity_score: float = 0.0
    gates: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "market": self.market,
            "pair": self.pair,
            "last_price": self.last_price,
            "change_24h": self.change_24h,
            "quote_volume": self.quote_volume,
            "spread_pct": self.spread_pct,
            "slippage_pct": self.slippage_pct,
            "liquidity_score": self.liquidity_score,
            "gates": self.gates,
        }


def estimate_slippage_pct(asks: dict[str, str], notional_quote: float) -> float | None:
    """Walk the ask side to fill ``notional_quote`` and return the volume-
    weighted premium over the best ask, in percent. None = not enough depth."""
    levels = sorted(((float(p), float(q)) for p, q in asks.items()), key=lambda x: x[0])
    if not levels or notional_quote <= 0:
        return None
    best = levels[0][0]
    remaining = notional_quote
    cost = 0.0
    qty = 0.0
    for price, size in levels:
        level_quote = price * size
        take = min(remaining, level_quote)
        cost += take
        qty += take / price
        remaining -= take
        if remaining <= 0:
            break
    if remaining > 0 or qty == 0:
        return None  # book too thin for our size
    avg_fill = cost / qty
    return (avg_fill - best) / best * 100.0


def depth_within_pct(book_side: dict[str, str], mid: float, pct: float = 1.0) -> float:
    """Total quote-value resting within ``pct``% of mid on one side."""
    total = 0.0
    lo, hi = mid * (1 - pct / 100), mid * (1 + pct / 100)
    for p, q in book_side.items():
        price = float(p)
        if lo <= price <= hi:
            total += price * float(q)
    return total


class Scanner:
    def __init__(self, market_data: MarketDataService):
        self.md = market_data

    async def scan(self, cfg: StrategyConfig, target_notional: float) -> list[Candidate]:
        """Return ranked candidates. ``target_notional`` is the expected
        position size in quote currency, used for the slippage estimate."""
        markets = await self.md.client.markets_details()
        by_symbol = {
            m["coindcx_name"]: m
            for m in markets
            if m.get("target_currency_short_name") == cfg.quote_currency
        }
        tickers = await self.md.tickers(max_age=float(cfg.scanner_interval_sec) / 2)

        prelim: list[Candidate] = []
        for t in tickers:
            meta = by_symbol.get(t.get("market"))
            if not meta:
                continue
            try:
                change = float(t.get("change_24_hour") or 0)
                last = float(t.get("last_price") or 0)
                base_vol = float(t.get("volume") or 0)
            except (TypeError, ValueError):
                continue
            if last <= 0:
                continue
            quote_volume = base_vol * last  # ticker volume is in base units
            cand = Candidate(
                market=t["market"],
                pair=meta.get("pair", ""),
                last_price=last,
                change_24h=change,
                quote_volume=quote_volume,
            )
            cand.gates["change_24h"] = change >= cfg.min_change_24h_pct
            cand.gates["quote_volume"] = quote_volume >= cfg.min_quote_volume
            if cand.gates["change_24h"] and cand.gates["quote_volume"] and cand.pair:
                prelim.append(cand)

        # Depth-check only the strongest movers to respect rate limits.
        prelim.sort(key=lambda c: c.quote_volume, reverse=True)
        survivors: list[Candidate] = []
        for cand in prelim[:MAX_ORDERBOOK_CHECKS]:
            try:
                book = await self.md.orderbook(cand.pair)
            except Exception as exc:
                log.warning("orderbook failed for %s: %s", cand.pair, exc)
                continue
            bids, asks = book["bids"], book["asks"]
            if not bids or not asks:
                continue
            best_bid = max(float(p) for p in bids)
            best_ask = min(float(p) for p in asks)
            mid = (best_bid + best_ask) / 2
            if mid <= 0:
                continue
            cand.spread_pct = (best_ask - best_bid) / mid * 100.0
            cand.slippage_pct = estimate_slippage_pct(asks, target_notional)
            cand.depth_quote_1pct = depth_within_pct(bids, mid) + depth_within_pct(asks, mid)

            cand.gates["spread"] = cand.spread_pct <= cfg.max_spread_pct
            cand.gates["slippage"] = (
                cand.slippage_pct is not None and cand.slippage_pct <= cfg.max_slippage_pct
            )
            if not (cand.gates["spread"] and cand.gates["slippage"]):
                continue
            cand.liquidity_score = (
                cand.quote_volume * cand.depth_quote_1pct / max(cand.spread_pct, 0.01)
            )
            survivors.append(cand)

        survivors.sort(key=lambda c: c.liquidity_score, reverse=True)
        return survivors[: cfg.scanner_top_n]
