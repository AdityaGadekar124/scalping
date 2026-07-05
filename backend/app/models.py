"""Shared runtime models."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class Fill:
    price: float
    quantity: float
    fee: float          # quote currency
    order_id: str | None = None


@dataclass
class Position:
    pair: str                    # B-PEPE_USDT
    market: str                  # PEPEUSDT
    mode: str                    # paper | live
    entry_price: float
    stop_price: float            # current (may trail)
    initial_stop: float
    take_profit_price: float
    size: float                  # base qty at entry
    remaining_size: float
    quote_size: float
    risk_amount: float
    atr_at_entry: float
    entry_reasons: dict
    slippage_estimate: float | None = None
    side: str = "buy"
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    opened_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    partial_taken: bool = False
    trailing_active: bool = False
    realized_pnl: float = 0.0    # from partial exits, quote ccy
    fees_paid: float = 0.0
    exit_value: float = 0.0      # quote received from exits so far
    exited_size: float = 0.0
    last_price: float | None = None

    @property
    def duration_seconds(self) -> int:
        return int((datetime.now(timezone.utc) - self.opened_at).total_seconds())

    def unrealized_pnl(self, price: float) -> float:
        return (price - self.entry_price) * self.remaining_size

    def r_multiple(self, total_pnl: float) -> float:
        return total_pnl / self.risk_amount if self.risk_amount > 0 else 0.0

    def to_dict(self) -> dict:
        price = self.last_price or self.entry_price
        upnl = self.unrealized_pnl(price)
        return {
            "id": self.id,
            "pair": self.pair,
            "market": self.market,
            "mode": self.mode,
            "side": self.side,
            "entry_price": self.entry_price,
            "stop_price": self.stop_price,
            "take_profit_price": self.take_profit_price,
            "size": self.size,
            "remaining_size": self.remaining_size,
            "quote_size": self.quote_size,
            "risk_amount": self.risk_amount,
            "last_price": price,
            "unrealized_pnl": upnl,
            "unrealized_r": self.r_multiple(upnl + self.realized_pnl),
            "realized_pnl": self.realized_pnl,
            "partial_taken": self.partial_taken,
            "trailing_active": self.trailing_active,
            "opened_at": self.opened_at.isoformat(),
            "duration_seconds": self.duration_seconds,
            "entry_reasons": self.entry_reasons,
        }
