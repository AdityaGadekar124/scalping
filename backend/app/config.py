"""Secrets and configuration.

Two layers:
  * ``Settings``     — secrets + deployment config, loaded from ``.env``
                       (server-side only, never sent to the frontend).
  * ``StrategyConfig`` — strategy thresholds, live-editable from the
                       dashboard and persisted to the Supabase ``config`` table.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# .env lives at the repo root, one level above backend/
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE), env_file_encoding="utf-8", extra="ignore"
    )

    # CoinDCX
    coindcx_api_key: str = ""
    coindcx_api_secret: str = ""

    # Supabase
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_anon_key: str = ""
    database_url: str = ""

    # App
    trading_mode: str = "paper"  # paper | live
    port: int = 8000
    host: str = "127.0.0.1"
    dashboard_auth_secret: str = ""
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    paper_starting_equity: float = 1000.0

    # Alerts
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    alert_webhook_url: str = ""

    log_level: str = "INFO"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@dataclass
class StrategyConfig:
    """Live-editable strategy thresholds. Defaults are conservative.

    Every field can be changed at runtime via PUT /config and is persisted
    to the Supabase ``config`` table so restarts keep the operator's values.
    """

    # --- Universe scanner ---
    quote_currency: str = "USDT"
    min_change_24h_pct: float = 40.0        # 24h pump floor
    min_quote_volume: float = 500_000.0     # 24h quote-volume floor
    max_spread_pct: float = 0.5             # bid/ask spread ceiling (%)
    max_slippage_pct: float = 0.35          # est. slippage ceiling for our size (%)
    scanner_interval_sec: int = 45
    scanner_top_n: int = 8                  # candidates passed to the signal engine

    # --- Higher-timeframe trend filter (15m + 1h) ---
    ema_fast: int = 20
    ema_slow: int = 50
    min_ema_slope_pct: float = 0.05         # EMA20 rise per bar (%), rejects flattening

    # --- Mid-timeframe pullback (5m) ---
    min_retrace_pct: float = 30.0
    max_retrace_pct: float = 50.0
    support_tolerance_pct: float = 0.5      # how close price must be to EMA20/VWAP

    # --- Lower-timeframe trigger (1m) ---
    rsi_period: int = 14
    volume_ma_period: int = 20
    volume_spike_mult: float = 1.5
    min_triggers: int = 2                   # of engulfing / RSI cross / volume spike

    # --- Risk (hard rules) ---
    risk_pct: float = 1.0                   # % of equity risked per trade
    atr_period: int = 14
    atr_stop_mult: float = 1.2              # stop = entry - mult * ATR(1m)
    rr_target: float = 1.5                  # take-profit at rr_target * risk
    partial_tp_enabled: bool = True
    partial_tp_fraction: float = 0.5        # fraction closed at TP1
    trailing_atr_mult: float = 1.0          # trail remainder by this * ATR
    time_stop_minutes: int = 7
    max_concurrent_positions: int = 2
    max_consecutive_losses: int = 3
    max_daily_drawdown_pct: float = 3.0
    # Set to YOUR real CoinDCX fee tier. The EV gate subtracts round-trip
    # fees + slippage from expected value; with high fees and tight stops it
    # will (correctly) veto every trade, so this number matters.
    taker_fee_pct: float = 0.2              # per side, %
    assumed_win_rate: float = 0.55          # for the pre-trade EV check
    min_notional_quote: float = 20.0        # skip dust-sized trades

    # --- Engine ---
    position_poll_sec: float = 3.0
    candle_limit: int = 120

    def to_dict(self) -> dict:
        return asdict(self)

    def update(self, patch: dict) -> dict:
        """Apply a partial update; returns the fields actually changed.

        Unknown keys are ignored; values are coerced to the field's type so
        a JSON "1.5" or 1 lands as float where the default is float.
        """
        changed: dict = {}
        valid = {f.name: f.type for f in fields(self)}
        for key, value in patch.items():
            if key not in valid:
                continue
            current = getattr(self, key)
            try:
                coerced = type(current)(value) if not isinstance(value, type(current)) else value
            except (TypeError, ValueError):
                continue
            if coerced != current:
                setattr(self, key, coerced)
                changed[key] = coerced
        return changed


settings = Settings()
strategy_config = StrategyConfig()
