"""OrderExecutor: paper (simulated) and live (CoinDCX) execution.

Both implement the same two calls so the engine never branches on mode:
    buy(market, pair, quantity, mark_price, slippage_pct)  -> Fill
    sell(market, pair, quantity, mark_price, slippage_pct) -> Fill
"""
from __future__ import annotations

import asyncio
import logging
import uuid

from ..config import StrategyConfig
from ..coindcx.private_client import PrivateClient
from ..models import Fill

log = logging.getLogger("executor")


class PaperExecutor:
    """Simulated fills against live prices: pay the estimated slippage on
    the way in and out, plus taker fees, so paper PnL is pessimistic-real."""

    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg

    async def buy(self, market: str, pair: str, quantity: float,
                  mark_price: float, slippage_pct: float | None) -> Fill:
        slip = (slippage_pct if slippage_pct is not None else 0.1) / 100.0
        price = mark_price * (1 + slip)
        fee = price * quantity * self.cfg.taker_fee_pct / 100.0
        return Fill(price=price, quantity=quantity, fee=fee,
                    order_id=f"paper-{uuid.uuid4().hex[:12]}")

    async def sell(self, market: str, pair: str, quantity: float,
                   mark_price: float, slippage_pct: float | None) -> Fill:
        slip = (slippage_pct if slippage_pct is not None else 0.1) / 100.0
        price = mark_price * (1 - slip)
        fee = price * quantity * self.cfg.taker_fee_pct / 100.0
        return Fill(price=price, quantity=quantity, fee=fee,
                    order_id=f"paper-{uuid.uuid4().hex[:12]}")


class LiveExecutor:
    """Real market orders on CoinDCX with idempotent client ids, status
    polling and partial-fill handling."""

    POLL_INTERVAL = 0.6
    FILL_TIMEOUT = 20.0

    def __init__(self, cfg: StrategyConfig, client: PrivateClient):
        self.cfg = cfg
        self.client = client

    async def buy(self, market: str, pair: str, quantity: float,
                  mark_price: float, slippage_pct: float | None) -> Fill:
        return await self._market_order(market, "buy", quantity, mark_price)

    async def sell(self, market: str, pair: str, quantity: float,
                   mark_price: float, slippage_pct: float | None) -> Fill:
        return await self._market_order(market, "sell", quantity, mark_price)

    async def _market_order(self, market: str, side: str, quantity: float,
                            mark_price: float) -> Fill:
        client_order_id = f"scalper-{uuid.uuid4().hex}"
        try:
            result = await self.client.create_order(
                market=market, side=side, order_type="market_order",
                total_quantity=quantity, client_order_id=client_order_id,
            )
        except Exception:
            # The order may have been placed even if the response was lost —
            # the idempotent client_order_id lets us look it up instead of
            # re-placing it.
            log.exception("create_order failed, checking by client_order_id")
            result = None

        order_id = None
        if result and isinstance(result, dict):
            orders = result.get("orders") or []
            if orders:
                order_id = orders[0].get("id")

        deadline = asyncio.get_event_loop().time() + self.FILL_TIMEOUT
        status: dict = {}
        while asyncio.get_event_loop().time() < deadline:
            try:
                status = await self.client.order_status(
                    order_id=order_id, client_order_id=None if order_id else client_order_id
                )
            except Exception as exc:
                log.warning("order_status failed: %s", exc)
                await asyncio.sleep(self.POLL_INTERVAL)
                continue
            state = (status.get("status") or "").lower()
            if state in {"filled", "closed"}:
                break
            if state in {"cancelled", "rejected"}:
                break
            await asyncio.sleep(self.POLL_INTERVAL)

        filled_qty = float(status.get("total_quantity", quantity)) - float(
            status.get("remaining_quantity", 0) or 0
        )
        avg_price = float(status.get("avg_price") or status.get("price_per_unit")
                          or mark_price)
        fee = float(status.get("fee_amount") or 0) or (
            avg_price * filled_qty * self.cfg.taker_fee_pct / 100.0
        )

        # Cancel any unfilled remainder of a partially-filled market order.
        state = (status.get("status") or "").lower()
        if order_id and state not in {"filled", "closed", "cancelled", "rejected"}:
            try:
                await self.client.cancel_order(order_id)
                log.warning("cancelled unfilled remainder of %s (%s)", order_id, market)
            except Exception as exc:
                log.error("cancel failed for %s: %s", order_id, exc)

        if filled_qty <= 0:
            raise RuntimeError(f"live {side} on {market} did not fill: {status}")
        return Fill(price=avg_price, quantity=filled_qty, fee=fee,
                    order_id=order_id or client_order_id)
