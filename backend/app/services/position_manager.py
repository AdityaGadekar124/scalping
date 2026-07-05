"""PositionManager: owns open positions and runs the exit logic.

Per monitoring tick, for each open position:
  * stop hit                     -> full exit  (stopped / trailing)
  * TP1 hit (partial TP on)      -> close a fraction, stop to breakeven,
                                    start ATR trailing on the remainder
  * TP hit (partial TP off)      -> full exit
  * time-stop expired            -> full exit
Kill switch flattens everything at market.
"""
from __future__ import annotations

import logging
from typing import Callable

from ..config import StrategyConfig
from ..models import Position
from .alerts import AlertService
from .journal import JournalService
from .risk_manager import RiskManager

log = logging.getLogger("positions")

# trades.status values per exit reason
STATUS_FOR_REASON = {
    "stop_loss": "stopped",
    "trailing_stop": "closed",
    "take_profit": "closed",
    "time_stop": "time_exit",
    "kill_switch": "closed",
    "manual": "closed",
}

DUST_FRACTION = 0.005  # remainder below 0.5% of original size counts as flat


class PositionManager:
    def __init__(self, cfg: StrategyConfig, journal: JournalService,
                 risk: RiskManager, alerts: AlertService,
                 broadcast: Callable[[dict], None]):
        self.cfg = cfg
        self.journal = journal
        self.risk = risk
        self.alerts = alerts
        self.broadcast = broadcast
        self.positions: dict[str, Position] = {}   # keyed by position id
        self.executor = None                       # set by the engine per mode

    # ------------------------------------------------------------------
    def has_position_on(self, pair: str) -> bool:
        return any(p.pair == pair for p in self.positions.values())

    def open_count(self) -> int:
        return len(self.positions)

    def snapshot(self) -> list[dict]:
        return [p.to_dict() for p in self.positions.values()]

    async def register_open(self, pos: Position) -> None:
        self.positions[pos.id] = pos
        await self.journal.insert_trade(pos)
        self.alerts.notify(
            f"ENTRY [{pos.mode}] {pos.market} @ {pos.entry_price:.10g} "
            f"size {pos.size:.6g} stop {pos.stop_price:.10g} tp {pos.take_profit_price:.10g}"
        )
        self.broadcast({"type": "trade_opened", "position": pos.to_dict()})

    # ------------------------------------------------------------------
    async def manage_tick(self, pos: Position, price: float,
                          atr_value: float | None) -> None:
        """Run exit rules for one position against the latest mark price."""
        pos.last_price = price

        if price <= pos.stop_price:
            reason = "trailing_stop" if pos.trailing_active else "stop_loss"
            await self.close_position(pos, price, reason)
            return

        if not pos.partial_taken and price >= pos.take_profit_price:
            if self.cfg.partial_tp_enabled and 0 < self.cfg.partial_tp_fraction < 1:
                await self._partial_exit(pos, price)
            else:
                await self.close_position(pos, price, "take_profit")
            return

        if pos.trailing_active and atr_value and atr_value > 0:
            trailed = price - self.cfg.trailing_atr_mult * atr_value
            if trailed > pos.stop_price:
                pos.stop_price = trailed
                await self.journal.update_trade_stop(pos)

        if pos.duration_seconds >= self.cfg.time_stop_minutes * 60:
            await self.close_position(pos, price, "time_stop")

    async def _partial_exit(self, pos: Position, price: float) -> None:
        qty = pos.remaining_size * self.cfg.partial_tp_fraction
        fill = await self.executor.sell(pos.market, pos.pair, qty, price,
                                        pos.slippage_estimate)
        pos.remaining_size -= fill.quantity
        pos.exited_size += fill.quantity
        pos.exit_value += fill.price * fill.quantity
        pos.realized_pnl += (fill.price - pos.entry_price) * fill.quantity
        pos.fees_paid += fill.fee
        pos.partial_taken = True
        pos.trailing_active = True
        pos.stop_price = max(pos.stop_price, pos.entry_price)  # breakeven floor
        log.info("partial TP %s: sold %.6g @ %.10g, trailing remainder",
                 pos.market, fill.quantity, fill.price)
        self.alerts.notify(
            f"PARTIAL TP [{pos.mode}] {pos.market} sold {fill.quantity:.6g} "
            f"@ {fill.price:.10g}, stop -> breakeven, trailing on"
        )
        await self.journal.update_trade_stop(pos)
        self.broadcast({"type": "positions_update", "positions": self.snapshot()})

        if pos.remaining_size <= pos.size * DUST_FRACTION:
            await self._finalize(pos, fill.price, "take_profit")

    async def close_position(self, pos: Position, mark_price: float,
                             reason: str) -> None:
        """Sell the entire remaining size at market and finalize."""
        if pos.remaining_size > pos.size * DUST_FRACTION:
            fill = await self.executor.sell(pos.market, pos.pair,
                                            pos.remaining_size, mark_price,
                                            pos.slippage_estimate)
            pos.exited_size += fill.quantity
            pos.exit_value += fill.price * fill.quantity
            pos.realized_pnl += (fill.price - pos.entry_price) * fill.quantity
            pos.fees_paid += fill.fee
            pos.remaining_size -= fill.quantity
            exit_price = fill.price
        else:
            exit_price = mark_price
        await self._finalize(pos, exit_price, reason)

    async def _finalize(self, pos: Position, last_exit_price: float,
                        reason: str) -> None:
        self.positions.pop(pos.id, None)
        blended_exit = (
            pos.exit_value / pos.exited_size if pos.exited_size > 0 else last_exit_price
        )
        pnl = pos.realized_pnl - pos.fees_paid
        status = STATUS_FOR_REASON.get(reason, "closed")

        self.risk.record_close(pnl)
        await self.journal.close_trade(pos, status, blended_exit, reason, pnl)
        await self.journal.append_equity(
            self.risk.equity, self.risk.daily_pnl, self.risk.consecutive_losses, pos.mode
        )
        r = pos.r_multiple(pnl)
        self.alerts.notify(
            f"EXIT [{pos.mode}] {pos.market} @ {blended_exit:.10g} ({reason}) "
            f"PnL {pnl:+.4f} ({r:+.2f}R) | equity {self.risk.equity:.2f}"
        )
        if self.risk.halted:
            self.alerts.notify(f"TRADING HALTED: {self.risk.halt_reason}")
        self.broadcast({
            "type": "trade_closed",
            "position_id": pos.id,
            "pair": pos.pair,
            "reason": reason,
            "pnl": pnl,
            "r_multiple": r,
            "equity": self.risk.equity,
        })

    async def flatten_all(self, get_price, reason: str = "kill_switch") -> int:
        """Close every open position at market. Returns count closed."""
        count = 0
        for pos in list(self.positions.values()):
            price = await get_price(pos.pair) or pos.last_price or pos.entry_price
            try:
                await self.close_position(pos, price, reason)
                count += 1
            except Exception:
                log.exception("flatten failed for %s", pos.pair)
        return count
