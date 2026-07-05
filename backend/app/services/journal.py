"""JournalService: every signal and trade becomes a Supabase row.

Uses the service-role key, server-side only. All Supabase calls are sync
under the hood, so they are pushed onto a worker thread; journal failures
are logged but never crash the trading loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from ..config import Settings
from ..models import Position

log = logging.getLogger("journal")


class JournalService:
    def __init__(self, settings: Settings):
        self._client = None
        if settings.supabase_url and settings.supabase_service_role_key:
            try:
                from supabase import create_client

                self._client = create_client(
                    settings.supabase_url, settings.supabase_service_role_key
                )
                log.info("Supabase journal connected")
            except Exception:
                log.exception("Supabase init failed — journaling disabled")
        else:
            log.warning("SUPABASE_URL / SERVICE_ROLE_KEY not set — journaling to logs only")

    @property
    def enabled(self) -> bool:
        return self._client is not None

    async def _run(self, fn, *args) -> Any:
        """Run a sync supabase call off the event loop; swallow errors."""
        if not self._client:
            return None
        try:
            return await asyncio.to_thread(fn, *args)
        except Exception:
            log.exception("journal write failed")
            return None

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------
    async def insert_trade(self, pos: Position) -> None:
        row = {
            "id": pos.id,
            "pair": pos.pair,
            "market": pos.market,
            "side": pos.side,
            "mode": pos.mode,
            "status": "open",
            "entry_price": pos.entry_price,
            "stop_price": pos.stop_price,
            "take_profit_price": pos.take_profit_price,
            "position_size": pos.size,
            "quote_size": pos.quote_size,
            "risk_amount": pos.risk_amount,
            "risk_pct": 1.0,
            "rr_target": (pos.take_profit_price - pos.entry_price)
            / max(pos.entry_price - pos.initial_stop, 1e-12),
            "atr_at_entry": pos.atr_at_entry,
            "entry_signal_reasons": pos.entry_reasons,
            "fees": pos.fees_paid,
            "slippage_estimate": pos.slippage_estimate,
        }
        log.info("JOURNAL entry %s %s @ %.10g stop %.10g", pos.pair, pos.mode,
                 pos.entry_price, pos.stop_price)
        await self._run(lambda: self._client.table("trades").insert(row).execute())

    async def close_trade(self, pos: Position, status: str, exit_price: float,
                          exit_reason: str, pnl: float) -> None:
        row = {
            "status": status,
            "exit_price": exit_price,
            "exit_reason": exit_reason,
            "pnl_absolute": pnl,
            "pnl_pct": pnl / pos.quote_size * 100.0 if pos.quote_size else None,
            "r_multiple": pos.r_multiple(pnl),
            "fees": pos.fees_paid,
            "duration_seconds": pos.duration_seconds,
        }
        log.info("JOURNAL exit %s %s pnl %.6g (%s)", pos.pair, pos.mode, pnl, exit_reason)
        await self._run(
            lambda: self._client.table("trades").update(row).eq("id", pos.id).execute()
        )

    async def update_trade_stop(self, pos: Position) -> None:
        await self._run(
            lambda: self._client.table("trades")
            .update({"stop_price": pos.stop_price})
            .eq("id", pos.id)
            .execute()
        )

    async def insert_signal(self, pair: str, snapshot: dict, gates: dict,
                            rejected_reason: str | None, acted_on: bool) -> None:
        row = {
            "pair": pair,
            "timeframe_snapshot": snapshot,
            "passed_gates": gates,
            "rejected_reason": rejected_reason,
            "acted_on": acted_on,
        }
        await self._run(lambda: self._client.table("signals").insert(row).execute())

    async def insert_candidates(self, candidates: list[dict]) -> None:
        if not candidates:
            return
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            {
                "scanned_at": now,
                "pair": c["pair"],
                "change_24h": c["change_24h"],
                "quote_volume": c["quote_volume"],
                "spread_pct": c["spread_pct"],
                "liquidity_score": c["liquidity_score"],
                "gates_passed": c["gates"],
            }
            for c in candidates
        ]
        await self._run(lambda: self._client.table("scanner_candidates").insert(rows).execute())

    async def append_equity(self, equity: float, daily_pnl: float,
                            consecutive_losses: int, mode: str) -> None:
        row = {
            "equity": equity,
            "daily_pnl": daily_pnl,
            "consecutive_losses": consecutive_losses,
            "mode": mode,
        }
        await self._run(lambda: self._client.table("equity_history").insert(row).execute())

    async def insert_backtest_run(self, row: dict) -> None:
        await self._run(lambda: self._client.table("backtest_runs").insert(row).execute())

    # ------------------------------------------------------------------
    # Config persistence
    # ------------------------------------------------------------------
    async def load_config(self) -> dict:
        result = await self._run(
            lambda: self._client.table("config").select("key,value").execute()
        )
        if not result or not result.data:
            return {}
        return {r["key"]: r["value"] for r in result.data}

    async def save_config(self, values: dict) -> None:
        if not values:
            return
        rows = [{"key": k, "value": v} for k, v in values.items()]
        await self._run(lambda: self._client.table("config").upsert(rows).execute())

    # ------------------------------------------------------------------
    # Reads (served to the frontend through the backend API)
    # ------------------------------------------------------------------
    async def get_trades(self, limit: int = 200, mode: str | None = None) -> list[dict]:
        def q():
            query = (
                self._client.table("trades")
                .select("*")
                .order("created_at", desc=True)
                .limit(limit)
            )
            if mode:
                query = query.eq("mode", mode)
            return query.execute()

        result = await self._run(q)
        return result.data if result else []

    async def get_signals(self, limit: int = 100) -> list[dict]:
        result = await self._run(
            lambda: self._client.table("signals")
            .select("*")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return result.data if result else []

    async def get_equity_history(self, limit: int = 500) -> list[dict]:
        result = await self._run(
            lambda: self._client.table("equity_history")
            .select("*")
            .order("recorded_at", desc=True)
            .limit(limit)
            .execute()
        )
        return list(reversed(result.data)) if result else []
