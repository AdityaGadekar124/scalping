"""RiskManager: hard, non-overridable risk rules.

Owns equity/drawdown/streak state and answers two questions:
  * may a new trade be opened right now?  (caps, halts, kill switch)
  * how big must it be?                   (exactly risk_pct of equity)

Pure math + injected state — no I/O — so it is unit-testable and shared
verbatim with the backtester.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone

from ..config import StrategyConfig

log = logging.getLogger("risk")


@dataclass
class SizingResult:
    approved: bool
    reason: str = ""
    position_size: float = 0.0     # base-asset quantity
    quote_size: float = 0.0        # notional in quote currency
    risk_amount: float = 0.0       # quote currency at risk
    expected_value: float = 0.0    # EV net of fees + slippage
    est_costs: float = 0.0         # round-trip fees + slippage, quote


class RiskManager:
    def __init__(self, cfg: StrategyConfig, starting_equity: float):
        self.cfg = cfg
        self.equity = starting_equity
        self.day_start_equity = starting_equity
        self.current_day: date = datetime.now(timezone.utc).date()
        self.consecutive_losses = 0
        self.daily_pnl = 0.0
        self.halted = False
        self.halt_reason = ""

    # ------------------------------------------------------------------
    # State transitions
    # ------------------------------------------------------------------
    def roll_day_if_needed(self) -> None:
        today = datetime.now(timezone.utc).date()
        if today != self.current_day:
            self.current_day = today
            self.day_start_equity = self.equity
            self.daily_pnl = 0.0
            self.consecutive_losses = 0
            if self.halted and self.halt_reason.startswith("daily"):
                self.halted = False
                self.halt_reason = ""
                log.info("new UTC day — daily halt cleared")

    def record_close(self, pnl: float) -> None:
        """Update equity and streak/drawdown halts after a trade closes."""
        self.equity += pnl
        self.daily_pnl += pnl
        if pnl < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

        if self.consecutive_losses >= self.cfg.max_consecutive_losses:
            self.halted = True
            self.halt_reason = (
                f"daily halt: {self.consecutive_losses} consecutive losses"
            )
            log.warning(self.halt_reason)
        drawdown_pct = self.daily_drawdown_pct()
        if drawdown_pct >= self.cfg.max_daily_drawdown_pct:
            self.halted = True
            self.halt_reason = f"daily halt: drawdown {drawdown_pct:.2f}%"
            log.warning(self.halt_reason)

    def daily_drawdown_pct(self) -> float:
        if self.day_start_equity <= 0:
            return 0.0
        return max(0.0, -self.daily_pnl / self.day_start_equity * 100.0)

    # ------------------------------------------------------------------
    # Pre-trade checks + sizing
    # ------------------------------------------------------------------
    def evaluate_trade(
        self,
        entry_price: float,
        stop_price: float,
        open_positions: int,
        slippage_pct: float | None = None,
    ) -> SizingResult:
        """Apply every hard rule; if approved, size to exactly risk_pct of
        current equity: size = (equity * risk%) / (entry - stop)."""
        self.roll_day_if_needed()

        if self.halted:
            return SizingResult(False, self.halt_reason)
        if open_positions >= self.cfg.max_concurrent_positions:
            return SizingResult(
                False, f"max concurrent positions ({self.cfg.max_concurrent_positions}) reached"
            )
        if entry_price <= 0 or stop_price <= 0 or stop_price >= entry_price:
            return SizingResult(False, "invalid entry/stop")

        stop_distance = entry_price - stop_price
        risk_amount = self.equity * (self.cfg.risk_pct / 100.0)
        position_size = risk_amount / stop_distance
        quote_size = position_size * entry_price

        if quote_size < self.cfg.min_notional_quote:
            return SizingResult(False, f"notional {quote_size:.2f} below minimum")
        # Never lever up: cap notional at available equity.
        if quote_size > self.equity:
            scale = self.equity / quote_size
            position_size *= scale
            quote_size = self.equity
            risk_amount *= scale

        # ---- Fee + slippage EV check ----
        slip_pct = slippage_pct if slippage_pct is not None else 0.1
        fees = quote_size * (self.cfg.taker_fee_pct / 100.0) * 2  # entry + exit
        slippage_cost = quote_size * (slip_pct / 100.0)
        est_costs = fees + slippage_cost
        reward = risk_amount * self.cfg.rr_target
        p = self.cfg.assumed_win_rate
        expected_value = p * (reward - est_costs) - (1 - p) * (risk_amount + est_costs)
        if expected_value <= 0:
            return SizingResult(
                False,
                f"negative net edge (EV {expected_value:.4f} after costs {est_costs:.4f})",
                expected_value=expected_value,
                est_costs=est_costs,
            )

        return SizingResult(
            True,
            "approved",
            position_size=position_size,
            quote_size=quote_size,
            risk_amount=risk_amount,
            expected_value=expected_value,
            est_costs=est_costs,
        )
