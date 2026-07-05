"""Backtester: replays historical 1m candles through the exact same
SignalEngine + RiskManager used live.

Higher timeframes are resampled from the 1m stream; at each completed 1m
bar the strategy sees only candles that had fully closed by then — no
lookahead. Fills pay taker fees + a fixed slippage assumption; when a bar
touches both stop and TP the stop is assumed to fill first (pessimistic).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..config import StrategyConfig
from ..services import indicators as ind
from ..services import signal_engine
from ..services.risk_manager import RiskManager

log = logging.getLogger("backtest")

MINUTE_MS = 60_000


@dataclass
class BacktestTrade:
    entry_time: int
    entry_price: float
    stop_price: float
    take_profit_price: float
    size: float
    risk_amount: float
    exit_time: int = 0
    exit_price: float = 0.0
    exit_reason: str = ""
    pnl: float = 0.0
    r_multiple: float = 0.0
    reasons: dict = field(default_factory=dict)


@dataclass
class BacktestResult:
    pair: str
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    avg_r: float = 0.0
    profit_factor: float = 0.0
    max_drawdown_pct: float = 0.0
    final_equity: float = 0.0
    starting_equity: float = 0.0
    equity_curve: list = field(default_factory=list)   # [{time, equity}]
    trades: list = field(default_factory=list)

    def summary(self) -> dict:
        return {
            "pair": self.pair,
            "total_trades": self.total_trades,
            "wins": self.wins,
            "losses": self.losses,
            "win_rate": round(self.win_rate, 4),
            "avg_r": round(self.avg_r, 3),
            "profit_factor": round(self.profit_factor, 3),
            "max_drawdown_pct": round(self.max_drawdown_pct, 2),
            "starting_equity": self.starting_equity,
            "final_equity": round(self.final_equity, 2),
        }


class _OpenSim:
    """Simulated open position mirroring PositionManager's exit rules."""

    def __init__(self, trade: BacktestTrade, cfg: StrategyConfig):
        self.t = trade
        self.cfg = cfg
        self.remaining = trade.size
        self.realized = 0.0        # gross realized pnl
        self.fees = trade.entry_price * trade.size * cfg.taker_fee_pct / 100.0
        self.exit_value = 0.0
        self.exited = 0.0
        self.partial_taken = False
        self.trailing = False
        self.stop = trade.stop_price

    def _sell(self, price: float, qty: float) -> None:
        self.realized += (price - self.t.entry_price) * qty
        self.fees += price * qty * self.cfg.taker_fee_pct / 100.0
        self.exit_value += price * qty
        self.exited += qty
        self.remaining -= qty

    def step(self, candle: dict, atr_value: float | None) -> str | None:
        """Advance one 1m candle. Returns exit reason when flat."""
        t, cfg = self.t, self.cfg

        # Pessimistic ordering: check the stop before the target.
        if candle["low"] <= self.stop:
            reason = "trailing_stop" if self.trailing else "stop_loss"
            self._sell(self.stop, self.remaining)
            return reason

        if not self.partial_taken and candle["high"] >= t.take_profit_price:
            if cfg.partial_tp_enabled and 0 < cfg.partial_tp_fraction < 1:
                self._sell(t.take_profit_price, self.remaining * cfg.partial_tp_fraction)
                self.partial_taken = True
                self.trailing = True
                self.stop = max(self.stop, t.entry_price)
            else:
                self._sell(t.take_profit_price, self.remaining)
                return "take_profit"

        if self.trailing and atr_value and atr_value > 0:
            trailed = candle["close"] - cfg.trailing_atr_mult * atr_value
            self.stop = max(self.stop, trailed)

        if candle["time"] - self.t.entry_time >= cfg.time_stop_minutes * MINUTE_MS:
            self._sell(candle["close"], self.remaining)
            return "time_stop"
        return None

    @property
    def pnl(self) -> float:
        return self.realized - self.fees

    @property
    def blended_exit(self) -> float:
        return self.exit_value / self.exited if self.exited else 0.0


def run_backtest(pair: str, candles_1m: list[dict], cfg: StrategyConfig,
                 starting_equity: float = 1000.0,
                 slippage_pct: float = 0.1) -> BacktestResult:
    result = BacktestResult(pair=pair, starting_equity=starting_equity)
    if len(candles_1m) < 200:
        log.warning("not enough 1m candles (%d) to backtest", len(candles_1m))
        return result

    c5_all = ind.resample(candles_1m, 5)
    c15_all = ind.resample(candles_1m, 15)
    c1h_all = ind.resample(candles_1m, 60)

    risk = RiskManager(cfg, starting_equity)
    open_sim: _OpenSim | None = None
    cooldown_until = 0
    current_day = None
    peak = starting_equity
    max_dd = 0.0
    gross_win = gross_loss = 0.0
    limit = cfg.candle_limit

    # Two-pointer indexes into the resampled series (candles closed so far).
    i5 = i15 = i1h = 0

    for i in range(60, len(candles_1m)):
        bar = candles_1m[i]
        bar_close_time = bar["time"] + MINUTE_MS

        # Simulated daily rollover, driven by candle time (UTC).
        day = datetime.fromtimestamp(bar["time"] / 1000, tz=timezone.utc).date()
        if day != current_day:
            current_day = day
            risk.day_start_equity = risk.equity
            risk.daily_pnl = 0.0
            risk.consecutive_losses = 0
            risk.halted = False
            risk.halt_reason = ""
        risk.current_day = datetime.now(timezone.utc).date()  # disable wall-clock roll

        while i5 < len(c5_all) and c5_all[i5]["time"] + 5 * MINUTE_MS <= bar_close_time:
            i5 += 1
        while i15 < len(c15_all) and c15_all[i15]["time"] + 15 * MINUTE_MS <= bar_close_time:
            i15 += 1
        while i1h < len(c1h_all) and c1h_all[i1h]["time"] + 60 * MINUTE_MS <= bar_close_time:
            i1h += 1

        # ---- manage an open position first ----
        if open_sim is not None:
            atr_series = ind.atr(candles_1m[max(0, i - cfg.atr_period * 3): i + 1],
                                 cfg.atr_period)
            reason = open_sim.step(bar, atr_series[-1])
            if reason:
                trade = open_sim.t
                trade.exit_time = bar["time"]
                trade.exit_price = open_sim.blended_exit
                trade.exit_reason = reason
                trade.pnl = open_sim.pnl
                trade.r_multiple = trade.pnl / trade.risk_amount if trade.risk_amount else 0.0
                risk.record_close(trade.pnl)
                result.trades.append(trade)
                result.equity_curve.append({"time": bar["time"], "equity": risk.equity})
                if trade.pnl >= 0:
                    gross_win += trade.pnl
                else:
                    gross_loss -= trade.pnl
                peak = max(peak, risk.equity)
                if peak > 0:
                    max_dd = max(max_dd, (peak - risk.equity) / peak * 100.0)
                cooldown_until = bar["time"] + 5 * MINUTE_MS
                open_sim = None
            continue

        # ---- look for a new entry ----
        if risk.halted or bar["time"] < cooldown_until:
            continue
        window_1m = candles_1m[max(0, i + 1 - limit): i + 1]
        sig = signal_engine.evaluate(
            pair,
            window_1m,
            c5_all[max(0, i5 - limit): i5],
            c15_all[max(0, i15 - limit): i15],
            c1h_all[max(0, i1h - limit): i1h],
            cfg,
        )
        if not sig.passed:
            continue
        sizing = risk.evaluate_trade(sig.entry_price, sig.stop_price,
                                     open_positions=0, slippage_pct=slippage_pct)
        if not sizing.approved:
            continue
        fill_price = sig.entry_price * (1 + slippage_pct / 100.0)
        stop_dist = cfg.atr_stop_mult * sig.atr_value
        trade = BacktestTrade(
            entry_time=bar["time"],
            entry_price=fill_price,
            stop_price=fill_price - stop_dist,
            take_profit_price=fill_price + stop_dist * cfg.rr_target,
            size=sizing.position_size,
            risk_amount=sizing.position_size * stop_dist,
            reasons=sig.reasons,
        )
        open_sim = _OpenSim(trade, cfg)

    # ---- metrics ----
    closed = result.trades
    result.total_trades = len(closed)
    result.final_equity = risk.equity
    if closed:
        rs = [t.r_multiple for t in closed]
        result.wins = sum(1 for t in closed if t.pnl > 0)
        result.losses = sum(1 for t in closed if t.pnl <= 0)
        result.win_rate = result.wins / len(closed)
        result.avg_r = sum(rs) / len(rs)
        result.profit_factor = gross_win / gross_loss if gross_loss > 0 else float("inf")
        result.max_drawdown_pct = max_dd
    return result
