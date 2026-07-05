"""IndicatorEngine: pure, dependency-free indicator math.

All functions take plain lists (floats or candle dicts with
open/high/low/close/volume keys) and return lists aligned to the input —
``None`` where the indicator is not yet defined. The live SignalEngine and
the backtester both call these, so they can never diverge.
"""
from __future__ import annotations

Candle = dict  # {time, open, high, low, close, volume}


def sma(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    window_sum = sum(values[:period])
    out[period - 1] = window_sum / period
    for i in range(period, len(values)):
        window_sum += values[i] - values[i - period]
        out[i] = window_sum / period
    return out


def ema(values: list[float], period: int) -> list[float | None]:
    """Standard EMA seeded with the SMA of the first ``period`` values."""
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2.0 / (period + 1)
    prev = sum(values[:period]) / period
    out[period - 1] = prev
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(closes: list[float], period: int = 14) -> list[float | None]:
    """Wilder's RSI."""
    out: list[float | None] = [None] * len(closes)
    if len(closes) < period + 1:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = _rsi_value(avg_gain, avg_loss)
    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = _rsi_value(avg_gain, avg_loss)
    return out


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def true_range(candles: list[Candle]) -> list[float | None]:
    out: list[float | None] = [None] * len(candles)
    for i, c in enumerate(candles):
        if i == 0:
            out[i] = c["high"] - c["low"]
            continue
        prev_close = candles[i - 1]["close"]
        out[i] = max(
            c["high"] - c["low"],
            abs(c["high"] - prev_close),
            abs(c["low"] - prev_close),
        )
    return out


def atr(candles: list[Candle], period: int = 14) -> list[float | None]:
    """Wilder-smoothed Average True Range."""
    out: list[float | None] = [None] * len(candles)
    trs = true_range(candles)
    if len(candles) < period + 1:
        return out
    prev = sum(trs[1 : period + 1]) / period  # skip the seed TR at index 0
    out[period] = prev
    for i in range(period + 1, len(candles)):
        prev = (prev * (period - 1) + trs[i]) / period
        out[i] = prev
    return out


def vwap(candles: list[Candle]) -> list[float | None]:
    """Cumulative VWAP over the supplied window (typical price weighted)."""
    out: list[float | None] = [None] * len(candles)
    cum_pv = cum_vol = 0.0
    for i, c in enumerate(candles):
        typical = (c["high"] + c["low"] + c["close"]) / 3.0
        cum_pv += typical * c["volume"]
        cum_vol += c["volume"]
        out[i] = cum_pv / cum_vol if cum_vol > 0 else None
    return out


def is_bullish_engulfing(prev: Candle, curr: Candle) -> bool:
    """Red candle fully engulfed by the following green candle's body."""
    prev_red = prev["close"] < prev["open"]
    curr_green = curr["close"] > curr["open"]
    return (
        prev_red
        and curr_green
        and curr["open"] <= prev["close"]
        and curr["close"] >= prev["open"]
        and (curr["close"] - curr["open"]) > (prev["open"] - prev["close"])
    )


def volume_spike(candles: list[Candle], ma_period: int = 20, mult: float = 1.5) -> bool:
    """True when the latest candle's volume exceeds mult × SMA(volume)."""
    if len(candles) < ma_period + 1:
        return False
    vols = [c["volume"] for c in candles]
    baseline = sum(vols[-ma_period - 1 : -1]) / ma_period  # exclude current candle
    return baseline > 0 and vols[-1] > mult * baseline


def last_impulse_leg(candles: list[Candle], lookback: int = 40) -> tuple[float, float] | None:
    """Find the most recent upward impulse: (swing_low, swing_high).

    Scans the last ``lookback`` candles for the highest high, then the
    lowest low that preceded it. Returns None when there is no rising leg.
    """
    window = candles[-lookback:]
    if len(window) < 5:
        return None
    hi_idx = max(range(len(window)), key=lambda i: window[i]["high"])
    if hi_idx == 0:
        return None
    lo_idx = min(range(hi_idx), key=lambda i: window[i]["low"])
    swing_low = window[lo_idx]["low"]
    swing_high = window[hi_idx]["high"]
    if swing_high <= swing_low:
        return None
    return swing_low, swing_high


def retracement_pct(swing_low: float, swing_high: float, current: float) -> float:
    """How much of the leg has been given back: 0% at the high, 100% at the low."""
    leg = swing_high - swing_low
    if leg <= 0:
        return 0.0
    return (swing_high - current) / leg * 100.0


def ema_slope_pct(ema_series: list[float | None], bars: int = 3) -> float | None:
    """Per-bar EMA slope over the last ``bars`` bars, as a % of the EMA."""
    if len(ema_series) < bars + 1:
        return None
    latest, earlier = ema_series[-1], ema_series[-1 - bars]
    if latest is None or earlier is None or earlier == 0:
        return None
    return (latest - earlier) / earlier / bars * 100.0


def resample(candles: list[Candle], factor: int) -> list[Candle]:
    """Aggregate 1m candles into ``factor``-minute candles (used by the
    backtester so every timeframe derives from the same 1m stream).
    Buckets align to epoch so live and backtest candle boundaries match."""
    if factor <= 1:
        return list(candles)
    buckets: dict[int, list[Candle]] = {}
    span = factor * 60_000
    for c in candles:
        buckets.setdefault(c["time"] // span, []).append(c)
    out: list[Candle] = []
    for key in sorted(buckets):
        group = sorted(buckets[key], key=lambda c: c["time"])
        out.append(
            {
                "time": key * span,
                "open": group[0]["open"],
                "high": max(c["high"] for c in group),
                "low": min(c["low"] for c in group),
                "close": group[-1]["close"],
                "volume": sum(c["volume"] for c in group),
            }
        )
    return out
