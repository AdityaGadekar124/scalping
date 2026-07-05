"""FastAPI entrypoint.

Run from the backend/ directory:
    uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from .api import routes
from .api.deps import check_ws_token
from .api.ws import hub
from .config import settings, strategy_config
from .services.engine import TradingEngine

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine = TradingEngine(settings, strategy_config, hub.broadcast)
    app.state.engine = engine
    await engine.startup()
    log.info("CoinDCX scalper backend up — PAPER mode, engine idle until /control/start")
    try:
        yield
    finally:
        await engine.shutdown()


app = FastAPI(title="CoinDCX Momentum Scalper", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(routes.router, prefix="/api")


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket, token: str = ""):
    if not check_ws_token(token):
        await ws.close(code=4401)
        return
    await hub.connect(ws)
    # Push a snapshot immediately so a fresh dashboard renders state.
    engine = ws.app.state.engine
    hub.broadcast({"type": "engine_status", "status": engine.status()})
    hub.broadcast({"type": "positions_update", "positions": engine.pm.snapshot()})
    if engine.candidates:
        hub.broadcast({"type": "scanner_update", "candidates": engine.candidates,
                       "scanned_at": engine.last_scan_at.isoformat()
                       if engine.last_scan_at else None,
                       "status": engine.status()})
    try:
        while True:
            await ws.receive_text()  # keepalive pings from the client
    except WebSocketDisconnect:
        hub.disconnect(ws)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False)
