"""Alert hooks: Telegram and/or generic JSON webhook. Fire-and-forget —
an alert failure must never affect trading."""
from __future__ import annotations

import asyncio
import logging

import httpx

from ..config import Settings

log = logging.getLogger("alerts")


class AlertService:
    def __init__(self, settings: Settings):
        self.telegram_token = settings.telegram_bot_token
        self.telegram_chat = settings.telegram_chat_id
        self.webhook_url = settings.alert_webhook_url
        self._client = httpx.AsyncClient(timeout=10.0)

    async def close(self) -> None:
        await self._client.aclose()

    def notify(self, text: str) -> None:
        """Schedule an alert without blocking the caller."""
        log.info("ALERT: %s", text)
        if self.telegram_token and self.telegram_chat:
            asyncio.ensure_future(self._send_telegram(text))
        if self.webhook_url:
            asyncio.ensure_future(self._send_webhook(text))

    async def _send_telegram(self, text: str) -> None:
        try:
            await self._client.post(
                f"https://api.telegram.org/bot{self.telegram_token}/sendMessage",
                json={"chat_id": self.telegram_chat, "text": text},
            )
        except Exception as exc:
            log.warning("telegram alert failed: %s", exc)

    async def _send_webhook(self, text: str) -> None:
        try:
            await self._client.post(self.webhook_url, json={"text": text})
        except Exception as exc:
            log.warning("webhook alert failed: %s", exc)
