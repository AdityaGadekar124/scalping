"""SignalEngine: the top-down multi-timeframe momentum-continuation logic.

Pure functions over candle lists — no I/O — so the live engine and the
backtester run the *exact same* code path:

  HTF gate (15m + 1h): close > EMA20 > EMA50, EMA20 sloping up on both.
  MTF gate (5m):       30–50% retrace of the last impulse into EMA20/VWAP.
  LTF trigger (1m):    volume spike (mandatory) + at least one of
                       bullish engulfing / RSI(14) reclaiming 50,
                       with >= cfg.min_triggers total.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import StrategyConfig
from . import indicators as ind


@dataclass
class SignalResult:
    pair: str
    passed: bool = False
    rejected_reason: str | None = None
    gates: dict = field(default_factory=dict)      # gate -> bool
    reasons: dict = field(default_factory=dict)    # journal-ready details
    snapshot: dict = field(default_factory=dict)   # HTF/MTF/LTF numbers
    # Entry parameters (set only when passed)
    entry_price: float | None = None
    stop_price: float | None = None
    take_profit_price: float | None = None
    atr_value: float | None = None


def _htf_ok(candles: list[dict], cfg: StrategyConfig, label: str,
            result: SignalResult) -> bool:
    closes = [c["close"] for c in candles]
    ema_fast = ind.ema(closes, cfg.ema_fast)
    ema_slow = ind.ema(closes, cfg.ema_slow)
    if not closes or ema_fast[-1] is None or ema_slow[-1] is None:
        result.snapshot[label] = {"error": "insufficient candles"}
        return False
    slope = ind.ema_slope_pct(ema_fast, bars=3)
    aligned = closes[-1] > ema_fast[-1] > ema_slow[-1]
    rising = slope is not None and slope >= cfg.min_ema_slope_pct
    result.snapshot[label] = {
        "close": closes[-1],
        f"ema{cfg.ema_fast}": round(ema_fast[-1], 10),
        f"ema{cfg.ema_slow}": round(ema_slow[-1], 10),
        "ema_slope_pct": round(slope, 4) if slope is not None else None,
        "aligned": aligned,
        "rising": rising,
    }
    return aligned and rising


def evaluate(pair: str, candles_1m: list[dict], candles_5m: list[dict],
             candles_15m: list[dict], candles_1h: list[dict],
             cfg: StrategyConfig) -> SignalResult:
    """Run all gates. Returns a SignalResult with entry/stop/TP populated
    when every gate passes."""
    result = SignalResult(pair=pair)

    # ---------------- Gate 1: higher-timeframe trend ----------------
    htf_15 = _htf_ok(candles_15m, cfg, "15m", result)
    htf_1h = _htf_ok(candles_1h, cfg, "1h", result)
    result.gates["htf_trend"] = htf_15 and htf_1h
    if not result.gates["htf_trend"]:
        result.rejected_reason = "HTF trend not aligned/rising (need close>EMA20>EMA50 on 15m & 1h)"
        return result

    # ---------------- Gate 2: mid-timeframe pullback ----------------
    closes_5m = [c["close"] for c in candles_5m]
    leg = ind.last_impulse_leg(candles_5m)
    ema20_5m = ind.ema(closes_5m, cfg.ema_fast)
    vwap_5m = ind.vwap(candles_5m)
    if leg is None or not closes_5m or ema20_5m[-1] is None:
        result.gates["mtf_pullback"] = False
        result.rejected_reason = "no impulse leg / insufficient 5m data"
        return result
    swing_low, swing_high = leg
    price = closes_5m[-1]
    retrace = ind.retracement_pct(swing_low, swing_high, price)
    near_support = False
    for level in (ema20_5m[-1], vwap_5m[-1]):
        if level and level > 0 and abs(price - level) / level * 100.0 <= cfg.support_tolerance_pct:
            near_support = True
    shallow = cfg.min_retrace_pct <= retrace <= cfg.max_retrace_pct
    result.snapshot["5m"] = {
        "swing_low": swing_low,
        "swing_high": swing_high,
        "retrace_pct": round(retrace, 2),
        "ema20": round(ema20_5m[-1], 10),
        "vwap": round(vwap_5m[-1], 10) if vwap_5m[-1] else None,
        "near_support": near_support,
    }
    result.gates["mtf_pullback"] = shallow and near_support
    result.reasons["pullback_pct"] = round(retrace, 2)
    if not result.gates["mtf_pullback"]:
        if not shallow:
            result.rejected_reason = (
                f"retrace {retrace:.1f}% outside {cfg.min_retrace_pct:.0f}–"
                f"{cfg.max_retrace_pct:.0f}% window"
            )
        else:
            result.rejected_reason = "pullback not at EMA20/VWAP support"
        return result

    # ---------------- Gate 3: 1m re-acceleration trigger ----------------
    if len(candles_1m) < max(cfg.rsi_period + 2, cfg.volume_ma_period + 2, cfg.atr_period + 2):
        result.gates["ltf_trigger"] = False
        result.rejected_reason = "insufficient 1m data"
        return result

    closes_1m = [c["close"] for c in candles_1m]
    rsi_series = ind.rsi(closes_1m, cfg.rsi_period)
    rsi_prev, rsi_now = rsi_series[-2], rsi_series[-1]
    rsi_cross = (
        rsi_prev is not None and rsi_now is not None and rsi_prev < 50.0 <= rsi_now
    )
    engulfing = ind.is_bullish_engulfing(candles_1m[-2], candles_1m[-1])
    vol_spike = ind.volume_spike(candles_1m, cfg.volume_ma_period, cfg.volume_spike_mult)

    triggers = {"bullish_engulfing": engulfing, "rsi_cross_50": rsi_cross,
                "volume_spike": vol_spike}
    n_triggers = sum(triggers.values())
    # Volume confirmation is mandatory, then need min_triggers total.
    triggered = vol_spike and n_triggers >= cfg.min_triggers

    result.snapshot["1m"] = {
        "close": closes_1m[-1],
        "rsi_prev": round(rsi_prev, 2) if rsi_prev is not None else None,
        "rsi_now": round(rsi_now, 2) if rsi_now is not None else None,
        **triggers,
    }
    result.gates["ltf_trigger"] = triggered
    result.reasons["triggers"] = triggers
    if not triggered:
        result.rejected_reason = (
            "no volume confirmation" if not vol_spike
            else f"only {n_triggers} trigger(s), need {cfg.min_triggers}"
        )
        return result

    # ---------------- Entry parameters ----------------
    atr_series = ind.atr(candles_1m, cfg.atr_period)
    atr_val = atr_series[-1]
    if not atr_val or atr_val <= 0:
        result.rejected_reason = "ATR unavailable"
        return result
    entry = closes_1m[-1]
    stop = entry - cfg.atr_stop_mult * atr_val
    if stop <= 0 or stop >= entry:
        result.rejected_reason = "degenerate stop"
        return result
    take_profit = entry + (entry - stop) * cfg.rr_target

    result.passed = True
    result.entry_price = entry
    result.stop_price = stop
    result.take_profit_price = take_profit
    result.atr_value = atr_val
    result.reasons.update(
        {
            "htf_trend": "close>EMA20>EMA50 rising on 15m & 1h",
            "entry": entry,
            "stop": stop,
            "take_profit": take_profit,
            "atr": atr_val,
        }
    )
    return result
