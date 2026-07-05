"""RiskManager unit tests — the 1%-risk sizing math and every hard cap."""
import math

import pytest

from app.config import StrategyConfig
from app.services.risk_manager import RiskManager


@pytest.fixture
def cfg():
    c = StrategyConfig()
    c.risk_pct = 1.0
    c.rr_target = 1.5
    c.taker_fee_pct = 0.1
    c.assumed_win_rate = 0.5
    c.max_concurrent_positions = 2
    c.max_consecutive_losses = 3
    c.max_daily_drawdown_pct = 3.0
    c.min_notional_quote = 10.0
    return c


# ---------------------------------------------------------------- sizing
def test_position_size_is_exactly_one_percent_risk(cfg):
    rm = RiskManager(cfg, starting_equity=10_000.0)
    entry, stop = 100.0, 98.0                     # 2.0 stop distance
    s = rm.evaluate_trade(entry, stop, open_positions=0, slippage_pct=0.05)
    assert s.approved
    # size = (equity * 1%) / (entry - stop) = 100 / 2 = 50
    assert math.isclose(s.position_size, 50.0)
    assert math.isclose(s.risk_amount, 100.0)     # exactly 1% of 10k
    assert math.isclose(s.quote_size, 5000.0)
    # sanity: if the stop is hit, loss == risk_amount
    loss = (entry - stop) * s.position_size
    assert math.isclose(loss, s.risk_amount)


def test_size_scales_with_equity(cfg):
    rm = RiskManager(cfg, starting_equity=2_000.0)
    s = rm.evaluate_trade(100.0, 98.0, 0, slippage_pct=0.05)
    assert math.isclose(s.position_size, 10.0)    # (2000*1%)/2
    assert math.isclose(s.risk_amount, 20.0)


def test_tight_stop_notional_capped_at_equity(cfg):
    # 0.2% stop would imply 5x equity notional — must be capped, with
    # risk scaled down proportionally (never lever up). Fees kept tiny so
    # the EV gate doesn't reject first (that path has its own test).
    cfg.taker_fee_pct = 0.01
    rm = RiskManager(cfg, starting_equity=1_000.0)
    s = rm.evaluate_trade(100.0, 99.8, 0, slippage_pct=0.005)
    assert s.approved
    assert s.quote_size <= 1_000.0 + 1e-9
    assert s.risk_amount < 10.0                   # scaled below 1% nominal


def test_invalid_stop_rejected(cfg):
    rm = RiskManager(cfg, starting_equity=10_000.0)
    assert not rm.evaluate_trade(100.0, 101.0, 0).approved   # stop above entry
    assert not rm.evaluate_trade(100.0, 100.0, 0).approved   # zero distance
    assert not rm.evaluate_trade(0.0, -1.0, 0).approved


def test_min_notional_rejected(cfg):
    rm = RiskManager(cfg, starting_equity=50.0)   # 1% risk => tiny position
    s = rm.evaluate_trade(100.0, 90.0, 0, slippage_pct=0.05)
    assert not s.approved
    assert "below minimum" in s.reason


# ---------------------------------------------------------------- caps
def test_max_concurrent_positions(cfg):
    rm = RiskManager(cfg, starting_equity=10_000.0)
    assert rm.evaluate_trade(100.0, 98.0, open_positions=1).approved
    s = rm.evaluate_trade(100.0, 98.0, open_positions=2)
    assert not s.approved and "concurrent" in s.reason


def test_consecutive_loss_halt(cfg):
    rm = RiskManager(cfg, starting_equity=10_000.0)
    rm.record_close(-50.0)
    rm.record_close(-50.0)
    assert not rm.halted
    rm.record_close(-50.0)                        # third straight loss
    assert rm.halted
    assert not rm.evaluate_trade(100.0, 98.0, 0).approved


def test_win_resets_loss_streak(cfg):
    rm = RiskManager(cfg, starting_equity=10_000.0)
    rm.record_close(-50.0)
    rm.record_close(-50.0)
    rm.record_close(75.0)
    assert rm.consecutive_losses == 0
    assert not rm.halted


def test_daily_drawdown_halt(cfg):
    rm = RiskManager(cfg, starting_equity=10_000.0)
    rm.record_close(-200.0)
    assert not rm.halted                          # 2% < 3% cap
    rm.record_close(150.0)                        # recover a bit
    rm.record_close(-300.0)                       # net -3.5% on the day
    assert rm.halted
    assert "drawdown" in rm.halt_reason


def test_equity_tracks_pnl(cfg):
    rm = RiskManager(cfg, starting_equity=1_000.0)
    rm.record_close(25.0)
    rm.record_close(-10.0)
    assert math.isclose(rm.equity, 1_015.0)
    assert math.isclose(rm.daily_pnl, 15.0)


# ---------------------------------------------------------------- EV gate
def test_negative_edge_skipped_when_costs_dominate(cfg):
    cfg.taker_fee_pct = 2.0                       # absurd fees
    rm = RiskManager(cfg, starting_equity=10_000.0)
    s = rm.evaluate_trade(100.0, 99.0, 0, slippage_pct=1.0)
    assert not s.approved
    assert "negative net edge" in s.reason


def test_positive_edge_passes_and_reports_costs(cfg):
    rm = RiskManager(cfg, starting_equity=10_000.0)
    s = rm.evaluate_trade(100.0, 98.0, 0, slippage_pct=0.05)
    assert s.approved
    assert s.expected_value > 0
    assert s.est_costs > 0
