"""TradingEngine: wires scanner -> signal engine -> risk -> execution.

Two loops:
  * scan loop     — every scanner_interval_sec: refresh the universe, run
                    the multi-timeframe signal evaluation on candidates,
                    open positions that pass every gate.
  * monitor loop  — every position_poll_sec: mark open positions to the
                    latest price and run the exit rules.

Hard state machine:
  engine_active   — loops do work (start/stop from the dashboard)
  kill_switched   — everything flattened, no entries until reset
  risk.halted     — daily loss cap tripped, entries blocked until UTC rollover
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Callable

from ..config import Settings, StrategyConfig
from ..coindcx.private_client import PrivateClient
from ..coindcx.public_client import PublicClient
from ..models import Position
from . import indicators as ind
from . import signal_engine
from .alerts import AlertService
from .journal import JournalService
from .market_data import MarketDataService
from .order_executor import LiveExecutor, PaperExecutor
from .position_manager import PositionManager
from .risk_manager import RiskManager
from .scanner import Scanner

log = logging.getLogger("engine")

LIVE_CONFIRM_PHRASE = "I UNDERSTAND THE RISKS"
REENTRY_COOLDOWN_SEC = 300  # don't chase a pair we just exited


class TradingEngine:
    def __init__(self, settings: Settings, cfg: StrategyConfig,
                 broadcast: Callable[[dict], None]):
        self.settings = settings
        self.cfg = cfg
        self._ws_broadcast = broadcast

        self.public = PublicClient()
        self.md = MarketDataService(self.public)
        self.scanner = Scanner(self.md)
        self.journal = JournalService(settings)
        self.alerts = AlertService(settings)

        # Always boot in paper — even with TRADING_MODE=live in .env, going
        # live requires the explicit runtime confirmation step (set_mode).
        self.mode = "paper"

        self.risk = RiskManager(cfg, settings.paper_starting_equity)
        self.pm = PositionManager(cfg, self.journal, self.risk, self.alerts,
                                  self._broadcast)
        self.pm.executor = PaperExecutor(cfg)
        self._private: PrivateClient | None = None

        self.engine_active = False
        self.kill_switched = False
        self.last_scan_at: datetime | None = None
        self.candidates: list[dict] = []
        self._cooldowns: dict[str, float] = {}
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------
    # Broadcast wrapper: track cooldowns, then forward to the WS hub.
    # ------------------------------------------------------------------
    def _broadcast(self, event: dict) -> None:
        if event.get("type") == "trade_closed":
            self._cooldowns[event["pair"]] = time.monotonic()
            event = {**event, "status": self.status()}
        try:
            self._ws_broadcast(event)
        except Exception:
            log.exception("broadcast failed")

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def startup(self) -> None:
        stored = await self.journal.load_config()
        if stored:
            changed = self.cfg.update(stored)
            if changed:
                log.info("loaded %d config overrides from Supabase", len(changed))
        self._tasks = [
            asyncio.create_task(self._scan_loop(), name="scan_loop"),
            asyncio.create_task(self._monitor_loop(), name="monitor_loop"),
        ]
        log.info("engine ready (mode=%s, journaling=%s)", self.mode,
                 self.journal.enabled)

    async def shutdown(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.public.close()
        await self.alerts.close()
        if self._private:
            await self._private.close()

    def start_trading(self) -> None:
        self.engine_active = True
        self.alerts.notify(f"Engine STARTED ({self.mode} mode)")
        self._broadcast({"type": "engine_status", "status": self.status()})

    def stop_trading(self) -> None:
        """Stop new entries; keep managing open positions."""
        self.engine_active = False
        self.alerts.notify("Engine STOPPED (open positions still managed)")
        self._broadcast({"type": "engine_status", "status": self.status()})

    async def kill(self) -> int:
        """Kill switch: halt everything and flatten all positions at market."""
        self.kill_switched = True
        self.engine_active = False
        count = await self.pm.flatten_all(self.md.last_price, reason="kill_switch")
        self.alerts.notify(f"KILL SWITCH: flattened {count} position(s), trading halted")
        self._broadcast({"type": "engine_status", "status": self.status()})
        return count

    def reset_kill(self) -> None:
        self.kill_switched = False
        self._broadcast({"type": "engine_status", "status": self.status()})

    # ------------------------------------------------------------------
    # Mode switching (paper <-> live)
    # ------------------------------------------------------------------
    async def set_mode(self, mode: str, confirm_phrase: str = "") -> str:
        if mode not in {"paper", "live"}:
            raise ValueError("mode must be paper or live")
        if self.pm.open_count() > 0:
            raise RuntimeError("close all open positions before switching mode")
        if mode == self.mode:
            return f"already in {mode} mode"

        if mode == "live":
            if self.settings.trading_mode != "live":
                raise RuntimeError(
                    "set TRADING_MODE=live in .env first (step 1 of 2)"
                )
            if confirm_phrase != LIVE_CONFIRM_PHRASE:
                raise RuntimeError(
                    f'confirmation phrase required: "{LIVE_CONFIRM_PHRASE}" (step 2 of 2)'
                )
            self._private = PrivateClient(
                self.settings.coindcx_api_key, self.settings.coindcx_api_secret
            )
            equity = await self._fetch_live_equity()
            self.mode = "live"
            self.pm.executor = LiveExecutor(self.cfg, self._private)
            self.risk = RiskManager(self.cfg, equity)
            self.pm.risk = self.risk
            self.alerts.notify(f"LIVE MODE ENABLED — equity {equity:.2f} "
                               f"{self.cfg.quote_currency}")
        else:
            self.mode = "paper"
            self.pm.executor = PaperExecutor(self.cfg)
            self.risk = RiskManager(self.cfg, self.settings.paper_starting_equity)
            self.pm.risk = self.risk
            self.alerts.notify("Back to PAPER mode")

        self.engine_active = False  # require an explicit start in the new mode
        self._broadcast({"type": "engine_status", "status": self.status()})
        return f"mode set to {self.mode}"

    async def _fetch_live_equity(self) -> float:
        balances = await self._private.balances()
        for b in balances:
            if b.get("currency") == self.cfg.quote_currency:
                return float(b.get("balance") or 0)
        raise RuntimeError(f"no {self.cfg.quote_currency} balance found")

    # ------------------------------------------------------------------
    # Loops
    # ------------------------------------------------------------------
    async def _scan_loop(self) -> None:
        while True:
            try:
                await self._scan_cycle()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("scan cycle failed")
            await asyncio.sleep(self.cfg.scanner_interval_sec)

    async def _scan_cycle(self) -> None:
        candidates = await self.scanner.scan(self.cfg, target_notional=self.risk.equity)
        self.candidates = [c.to_dict() for c in candidates]
        self.last_scan_at = datetime.now(timezone.utc)
        await self.journal.insert_candidates(self.candidates)
        self._broadcast({
            "type": "scanner_update",
            "candidates": self.candidates,
            "scanned_at": self.last_scan_at.isoformat(),
            "status": self.status(),
        })

        if not self.entries_allowed():
            return
        for cand in candidates:
            if not self.entries_allowed():
                break
            if self.pm.has_position_on(cand.pair):
                continue
            cooled = self._cooldowns.get(cand.pair)
            if cooled and time.monotonic() - cooled < REENTRY_COOLDOWN_SEC:
                continue
            try:
                await self._evaluate_and_enter(cand)
            except Exception:
                log.exception("evaluation failed for %s", cand.pair)

    def entries_allowed(self) -> bool:
        self.risk.roll_day_if_needed()
        return (self.engine_active and not self.kill_switched
                and not self.risk.halted)

    async def _evaluate_and_enter(self, cand) -> None:
        limit = self.cfg.candle_limit
        c1, c5, c15, c1h = await asyncio.gather(
            self.md.candles(cand.pair, "1m", limit),
            self.md.candles(cand.pair, "5m", limit),
            self.md.candles(cand.pair, "15m", limit),
            self.md.candles(cand.pair, "1h", limit),
        )
        result = signal_engine.evaluate(cand.pair, c1, c5, c15, c1h, self.cfg)

        opened = False
        if result.passed:
            sizing = self.risk.evaluate_trade(
                result.entry_price, result.stop_price,
                open_positions=self.pm.open_count(),
                slippage_pct=cand.slippage_pct,
            )
            if sizing.approved:
                await self._open_position(cand, result, sizing)
                opened = True
            else:
                result.rejected_reason = f"risk: {sizing.reason}"
                log.info("signal on %s rejected by risk manager: %s",
                         cand.pair, sizing.reason)

        await self.journal.insert_signal(
            cand.pair, result.snapshot, result.gates, result.rejected_reason, opened
        )
        self._broadcast({
            "type": "signal",
            "pair": cand.pair,
            "passed": result.passed,
            "acted_on": opened,
            "gates": result.gates,
            "rejected_reason": result.rejected_reason,
        })

    async def _open_position(self, cand, result, sizing) -> None:
        fill = await self.pm.executor.buy(
            cand.market, cand.pair, sizing.position_size,
            result.entry_price, cand.slippage_pct,
        )
        # Re-anchor stop/TP to the actual fill so R geometry holds.
        stop_dist = self.cfg.atr_stop_mult * result.atr_value
        stop = fill.price - stop_dist
        tp = fill.price + stop_dist * self.cfg.rr_target
        pos = Position(
            pair=cand.pair,
            market=cand.market,
            mode=self.mode,
            entry_price=fill.price,
            stop_price=stop,
            initial_stop=stop,
            take_profit_price=tp,
            size=fill.quantity,
            remaining_size=fill.quantity,
            quote_size=fill.price * fill.quantity,
            risk_amount=fill.quantity * stop_dist,
            atr_at_entry=result.atr_value,
            entry_reasons={**result.reasons, "gates": result.gates,
                           "scanner": cand.gates},
            slippage_estimate=cand.slippage_pct,
        )
        pos.fees_paid += fill.fee
        await self.pm.register_open(pos)

    async def _monitor_loop(self) -> None:
        while True:
            try:
                await self._monitor_tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("monitor tick failed")
            await asyncio.sleep(self.cfg.position_poll_sec)

    async def _monitor_tick(self) -> None:
        if not self.pm.positions:
            return
        for pos in list(self.pm.positions.values()):
            try:
                candles = await self.md.candles(pos.pair, "1m",
                                                self.cfg.atr_period * 3, max_age=2.0)
                if not candles:
                    continue
                price = candles[-1]["close"]
                atr_series = ind.atr(candles, self.cfg.atr_period)
                await self.pm.manage_tick(pos, price, atr_series[-1])
            except Exception:
                log.exception("manage tick failed for %s", pos.pair)
        self._broadcast({"type": "positions_update", "positions": self.pm.snapshot()})

    # ------------------------------------------------------------------
    async def apply_config_patch(self, patch: dict) -> dict:
        changed = self.cfg.update(patch)
        if changed:
            await self.journal.save_config(changed)
            self._broadcast({"type": "config_update", "changed": changed,
                             "config": self.cfg.to_dict()})
            log.info("config updated: %s", changed)
        return changed

    def status(self) -> dict:
        if self.kill_switched:
            state = "kill_switched"
        elif self.risk.halted:
            state = "halted"
        elif self.engine_active:
            state = "active"
        else:
            state = "stopped"
        return {
            "state": state,
            "mode": self.mode,
            "engine_active": self.engine_active,
            "kill_switched": self.kill_switched,
            "halted": self.risk.halted,
            "halt_reason": self.risk.halt_reason,
            "equity": self.risk.equity,
            "daily_pnl": self.risk.daily_pnl,
            "daily_drawdown_pct": self.risk.daily_drawdown_pct(),
            "consecutive_losses": self.risk.consecutive_losses,
            "open_positions": self.pm.open_count(),
            "max_positions": self.cfg.max_concurrent_positions,
            "journaling": self.journal.enabled,
            "last_scan_at": self.last_scan_at.isoformat() if self.last_scan_at else None,
        }
