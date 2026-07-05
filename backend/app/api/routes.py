"""REST API for the dashboard. Everything requires the bearer secret."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..coindcx.public_client import VALID_INTERVALS
from .deps import require_auth

router = APIRouter(dependencies=[Depends(require_auth)])


def engine(request: Request):
    return request.app.state.engine


# ---------------------------------------------------------------- status
@router.get("/status")
async def get_status(request: Request):
    return engine(request).status()


# ---------------------------------------------------------------- scanner
@router.get("/scanner/candidates")
async def scanner_candidates(request: Request):
    eng = engine(request)
    return {
        "scanned_at": eng.last_scan_at.isoformat() if eng.last_scan_at else None,
        "candidates": eng.candidates,
    }


# ---------------------------------------------------------------- positions
@router.get("/positions")
async def positions(request: Request):
    return {"positions": engine(request).pm.snapshot()}


class ClosePositionBody(BaseModel):
    position_id: str


@router.post("/positions/close")
async def close_position(body: ClosePositionBody, request: Request):
    eng = engine(request)
    pos = eng.pm.positions.get(body.position_id)
    if not pos:
        raise HTTPException(404, "position not found")
    price = await eng.md.last_price(pos.pair) or pos.entry_price
    await eng.pm.close_position(pos, price, "manual")
    return {"ok": True}


# ---------------------------------------------------------------- journal
@router.get("/journal")
async def journal(request: Request, limit: int = Query(200, le=1000),
                  mode: str | None = Query(None, pattern="^(paper|live)$")):
    return {"trades": await engine(request).journal.get_trades(limit, mode)}


@router.get("/signals")
async def signals(request: Request, limit: int = Query(100, le=500)):
    return {"signals": await engine(request).journal.get_signals(limit)}


@router.get("/pnl")
async def pnl(request: Request, limit: int = Query(500, le=5000)):
    eng = engine(request)
    return {
        "status": eng.status(),
        "equity_history": await eng.journal.get_equity_history(limit),
    }


# ---------------------------------------------------------------- market data
@router.get("/market/candles")
async def market_candles(request: Request, pair: str,
                         interval: str = Query("1m"),
                         limit: int = Query(150, le=500)):
    if interval not in VALID_INTERVALS:
        raise HTTPException(400, f"interval must be one of {sorted(VALID_INTERVALS)}")
    return {"candles": await engine(request).md.candles(pair, interval, limit)}


# ---------------------------------------------------------------- config
@router.get("/config")
async def get_config(request: Request):
    return {"config": engine(request).cfg.to_dict()}


@router.put("/config")
async def put_config(patch: dict, request: Request):
    if not isinstance(patch, dict):
        raise HTTPException(400, "body must be an object of {field: value}")
    changed = await engine(request).apply_config_patch(patch)
    return {"changed": changed, "config": engine(request).cfg.to_dict()}


# ---------------------------------------------------------------- control
class ModeBody(BaseModel):
    mode: str = Field(pattern="^(paper|live)$")
    confirm_phrase: str = ""


@router.post("/control/start")
async def control_start(request: Request):
    eng = engine(request)
    if eng.kill_switched:
        raise HTTPException(409, "kill switch engaged — reset it first")
    eng.start_trading()
    return {"status": eng.status()}


@router.post("/control/stop")
async def control_stop(request: Request):
    eng = engine(request)
    eng.stop_trading()
    return {"status": eng.status()}


@router.post("/control/kill")
async def control_kill(request: Request):
    eng = engine(request)
    closed = await eng.kill()
    return {"closed_positions": closed, "status": eng.status()}


@router.post("/control/reset-kill")
async def control_reset_kill(request: Request):
    eng = engine(request)
    eng.reset_kill()
    return {"status": eng.status()}


@router.post("/control/mode")
async def control_mode(body: ModeBody, request: Request):
    eng = engine(request)
    try:
        message = await eng.set_mode(body.mode, body.confirm_phrase)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    return {"message": message, "status": eng.status()}
