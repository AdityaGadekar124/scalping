"""Backtest CLI.

    cd backend
    python -m app.backtest.run --pair B-PEPE_USDT --days 3
    python -m app.backtest.run --pair B-PEPE_USDT --days 7 --save   # persist to Supabase
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time

import httpx

from ..coindcx.http import request_with_backoff
from ..coindcx.public_client import PUBLIC_BASE
from ..config import settings, strategy_config
from ..services.journal import JournalService
from .backtester import run_backtest

log = logging.getLogger("backtest.run")

MINUTE_MS = 60_000
PAGE_LIMIT = 500


async def fetch_1m_history(pair: str, days: int) -> list[dict]:
    """Page backwards through /market_data/candles using endTime."""
    end = int(time.time() * 1000)
    start = end - days * 24 * 60 * MINUTE_MS
    out: dict[int, dict] = {}
    async with httpx.AsyncClient(timeout=20.0) as client:
        cursor = end
        while cursor > start:
            resp = await request_with_backoff(
                client, "GET", f"{PUBLIC_BASE}/market_data/candles",
                params={"pair": pair, "interval": "1m", "limit": PAGE_LIMIT,
                        "endTime": cursor},
            )
            page = resp.json()
            if not isinstance(page, list) or not page:
                break
            for c in page:
                ts = int(c["time"])
                out[ts] = {
                    "time": ts,
                    "open": float(c["open"]),
                    "high": float(c["high"]),
                    "low": float(c["low"]),
                    "close": float(c["close"]),
                    "volume": float(c["volume"]),
                }
            oldest = min(int(c["time"]) for c in page)
            if oldest >= cursor:
                break
            cursor = oldest - 1
            await asyncio.sleep(0.25)  # be gentle with the public API
    candles = [out[t] for t in sorted(out) if t >= start]
    log.info("fetched %d 1m candles for %s (%d days)", len(candles), pair, days)
    return candles


async def main() -> None:
    parser = argparse.ArgumentParser(description="Replay the strategy on history")
    parser.add_argument("--pair", required=True, help="e.g. B-PEPE_USDT")
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--equity", type=float, default=1000.0)
    parser.add_argument("--slippage-pct", type=float, default=0.1)
    parser.add_argument("--save", action="store_true", help="store run in Supabase")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    candles = await fetch_1m_history(args.pair, args.days)
    result = run_backtest(args.pair, candles, strategy_config,
                          starting_equity=args.equity,
                          slippage_pct=args.slippage_pct)

    print("\n=== Backtest result ===")
    print(json.dumps(result.summary(), indent=2))
    if result.trades:
        print(f"\n{'entry time':<22}{'entry':>14}{'exit':>14}{'reason':>16}"
              f"{'PnL':>12}{'R':>8}")
        for t in result.trades:
            entry_dt = time.strftime("%Y-%m-%d %H:%M", time.gmtime(t.entry_time / 1000))
            print(f"{entry_dt:<22}{t.entry_price:>14.8g}{t.exit_price:>14.8g}"
                  f"{t.exit_reason:>16}{t.pnl:>12.4f}{t.r_multiple:>8.2f}")

    if args.save:
        journal = JournalService(settings)
        await journal.insert_backtest_run({
            "pair": args.pair,
            "interval_days": args.days,
            "params": strategy_config.to_dict(),
            "total_trades": result.total_trades,
            "win_rate": result.win_rate,
            "avg_r": result.avg_r,
            "profit_factor": None if result.profit_factor == float("inf")
            else result.profit_factor,
            "max_drawdown": result.max_drawdown_pct,
            "equity_curve": result.equity_curve,
            "trades": [
                {
                    "entry_time": t.entry_time, "exit_time": t.exit_time,
                    "entry_price": t.entry_price, "exit_price": t.exit_price,
                    "exit_reason": t.exit_reason, "pnl": t.pnl,
                    "r_multiple": t.r_multiple,
                }
                for t in result.trades
            ],
        })
        print("\nsaved to Supabase backtest_runs")


if __name__ == "__main__":
    asyncio.run(main())
