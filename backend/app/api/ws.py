"""WebSocket hub: fan-out of engine events to connected dashboards."""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import WebSocket

log = logging.getLogger("ws")


class ConnectionHub:
    def __init__(self):
        self._connections: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)
        log.info("ws client connected (%d total)", len(self._connections))

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    def broadcast(self, event: dict) -> None:
        """Non-blocking broadcast, callable from anywhere in the engine."""
        if not self._connections:
            return
        payload = json.dumps(event, default=str)
        for ws in list(self._connections):
            asyncio.ensure_future(self._send(ws, payload))

    async def _send(self, ws: WebSocket, payload: str) -> None:
        try:
            await ws.send_text(payload)
        except Exception:
            self.disconnect(ws)


hub = ConnectionHub()
