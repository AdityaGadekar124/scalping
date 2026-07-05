"""IndicatorEngine unit tests — known-value and property checks."""
import math

from app.services import indicators as ind


def make_candle(o, h, l, c, v=100.0, t=0):
    return {"time": t, "open": o, "high": h, "low": l, "close": c, "volume": v}


# ---------------------------------------------------------------- SMA / EMA
def test_sma_known_values():
    out = ind.sma([1, 2, 3, 4, 5], 3)
    assert out[:2] == [None, None]
    assert out[2] == 2.0 and out[3] == 3.0 and out[4] == 4.0


def test_ema_seeds_with_sma_and_converges():
    values = [10.0] * 50
    out = ind.ema(values, 20)
    assert out[18] is None
    assert math.isclose(out[19], 10.0)
    assert math.isclose(out[-1], 10.0)


def test_ema_reacts_to_trend():
    values = list(range(1, 101))  # steadily rising
    out = ind.ema([float(v) for v in values], 20)
    assert out[-1] < values[-1]          # EMA lags price
    assert out[-1] > out[-10]            # but rises with it


# ---------------------------------------------------------------- RSI
def test_rsi_all_gains_is_100():
    closes = [float(i) for i in range(1, 30)]
    out = ind.rsi(closes, 14)
    assert out[14] == 100.0


def test_rsi_all_losses_near_zero():
    closes = [float(i) for i in range(30, 1, -1)]
    out = ind.rsi(closes, 14)
    assert out[-1] < 1.0


def test_rsi_flat_alternation_near_50():
    closes = []
    for i in range(40):
        closes.append(100.0 + (1 if i % 2 == 0 else -1))
    out = ind.rsi(closes, 14)
    assert 40.0 < out[-1] < 60.0


# ---------------------------------------------------------------- ATR
def test_atr_constant_range():
    # Every candle has the same 2-point range, no gaps -> ATR == 2.
    candles = [make_candle(10, 11, 9, 10, t=i) for i in range(40)]
    out = ind.atr(candles, 14)
    assert out[13] is None
    assert math.isclose(out[-1], 2.0, rel_tol=1e-9)


def test_atr_uses_gap_true_range():
    candles = [make_candle(10, 11, 9, 10, t=i) for i in range(20)]
    candles.append(make_candle(20, 21, 19, 20, t=20))  # 10-point gap up
    out = ind.atr(candles, 14)
    assert out[-1] > out[-2]  # gap inflates the ATR


# ---------------------------------------------------------------- VWAP
def test_vwap_single_price():
    candles = [make_candle(5, 5, 5, 5, v=10, t=i) for i in range(10)]
    out = ind.vwap(candles)
    assert all(math.isclose(v, 5.0) for v in out)


def test_vwap_weights_by_volume():
    candles = [
        make_candle(10, 10, 10, 10, v=1, t=0),
        make_candle(20, 20, 20, 20, v=3, t=1),
    ]
    out = ind.vwap(candles)
    assert math.isclose(out[-1], (10 * 1 + 20 * 3) / 4)


# ---------------------------------------------------------------- patterns
def test_bullish_engulfing_detected():
    prev = make_candle(10.0, 10.2, 9.4, 9.5)          # red
    curr = make_candle(9.45, 10.6, 9.4, 10.3)         # green, engulfs body
    assert ind.is_bullish_engulfing(prev, curr)


def test_bullish_engulfing_rejects_small_green():
    prev = make_candle(10.0, 10.2, 9.4, 9.5)
    curr = make_candle(9.6, 9.9, 9.5, 9.8)            # inside bar
    assert not ind.is_bullish_engulfing(prev, curr)


def test_volume_spike():
    candles = [make_candle(1, 1, 1, 1, v=100, t=i) for i in range(21)]
    candles.append(make_candle(1, 1, 1, 1, v=200, t=21))   # 2x baseline
    assert ind.volume_spike(candles, 20, 1.5)
    candles[-1]["volume"] = 120                             # only 1.2x
    assert not ind.volume_spike(candles, 20, 1.5)


# ---------------------------------------------------------------- structure
def test_last_impulse_leg_and_retracement():
    candles = []
    prices = list(range(10, 30)) + list(range(30, 24, -1))  # up leg then pullback
    for i, p in enumerate(prices):
        candles.append(make_candle(p, p + 0.5, p - 0.5, p, t=i))
    leg = ind.last_impulse_leg(candles)
    assert leg is not None
    swing_low, swing_high = leg
    assert swing_low < swing_high
    # halfway between the swing points must be a ~50% retrace
    mid = (swing_low + swing_high) / 2
    assert math.isclose(ind.retracement_pct(swing_low, swing_high, mid), 50.0)
    assert ind.retracement_pct(swing_low, swing_high, swing_high) == 0.0
    assert ind.retracement_pct(swing_low, swing_high, swing_low) == 100.0


def test_resample_5m_alignment():
    base = 1_700_000_040_000  # NOT bucket-aligned on purpose
    candles = [
        make_candle(i, i + 1, i - 1, i + 0.5, v=10, t=base + i * 60_000)
        for i in range(10)
    ]
    out = ind.resample(candles, 5)
    assert all(c["time"] % (5 * 60_000) == 0 for c in out)
    assert sum(c["volume"] for c in out) == sum(c["volume"] for c in candles)
    assert max(c["high"] for c in out) == max(c["high"] for c in candles)
