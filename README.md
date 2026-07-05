# CoinDCX Momentum Scalper

Full-stack automated crypto scalping system for the CoinDCX exchange:
a Python/FastAPI backend that scans for high-momentum, high-liquidity coins
and executes short-duration momentum-continuation scalps with hard 1%-per-trade
risk management, a React dashboard, and a Supabase (Postgres) trade journal.

> ⚠️ **Disclaimer:** automated scalping is extremely high-risk. This software
> can lose money quickly, including your entire capital. It is provided for
> educational purposes, is not financial advice, and comes with no warranty.
> **Default mode is PAPER.** Only enable live trading after extensive paper
> testing, and only with funds you can afford to lose.

## How the strategy works

1. **Universe scanner** (every 45s, configurable) — keeps only coins with
   24h change ≥ +40%, 24h quote volume above a floor, tight bid/ask spread,
   and enough order-book depth that our position size fills with acceptable
   slippage. Survivors are ranked by liquidity score (volume × depth ÷ spread).
2. **Higher-timeframe trend filter** (15m + 1h) — requires
   `close > EMA20 > EMA50` with the EMAs actually sloping up; flattening
   trends are rejected.
3. **Mid-timeframe structure** (5m) — requires a shallow 30–50% retracement
   of the last impulse leg into EMA20 or VWAP support.
4. **Entry trigger** (1m) — enters long only on re-acceleration: a volume
   spike > 1.5× the 20-candle average (mandatory) plus at least one of a
   bullish engulfing candle or RSI(14) reclaiming 50.
5. **Risk management (non-overridable)** —
   * position size = `(equity × 1%) / (entry − stop)` — exactly 1% at risk;
   * ATR(14)-based stop (~1.2× ATR below entry, configurable);
   * take-profit at a configurable R:R (default 1:1.5) with optional partial
     TP + ATR trailing stop on the remainder;
   * time-stop force-exit (default 7 minutes);
   * daily halt after N consecutive losses or Y% daily drawdown;
   * max concurrent positions cap;
   * pre-trade EV check that subtracts taker fees + estimated slippage and
     skips trades with negative net edge.

Every scanned candidate, evaluated signal (accepted *or* rejected, with
reasons), trade entry/exit, and equity point is journaled to Supabase.

## Repo layout

```
backend/
  app/
    config.py            .env secrets loader + live-editable StrategyConfig
    coindcx/             public (candles/ticker/orderbook) + HMAC-signed private client
    services/
      market_data.py     cached market data access
      scanner.py         universe scanner (momentum/volume/spread/slippage gates)
      indicators.py      IndicatorEngine: EMA, RSI, ATR, VWAP, volume MA, engulfing
      signal_engine.py   multi-timeframe gate logic (shared with the backtester)
      risk_manager.py    sizing, caps, daily halts, EV gate
      order_executor.py  paper + live executors (retries, idempotent client ids)
      position_manager.py  partial TP, trailing, time-stop, kill-switch flatten
      journal.py         Supabase journal writes/reads
      alerts.py          Telegram / webhook alerts
      engine.py          orchestrator (scan loop + position monitor loop)
    backtest/            replay history through the same signal engine + risk manager
    api/                 REST routes, WebSocket hub, bearer auth
    main.py              FastAPI entrypoint
  tests/                 unit tests (indicators + risk sizing math)
frontend/                React + Vite + lightweight-charts dashboard
supabase/migrations/     SQL schema (trades, signals, scanner_candidates,
                         equity_history, config, backtest_runs) + RLS
.env.example             template for all secrets/config
```

## Setup

### 0. Prerequisites

* Python 3.11+ (3.13 tested), Node 18+ (20 tested)
* A [Supabase](https://supabase.com) project (free tier is fine)
* CoinDCX account + API key (only needed for LIVE mode)

### 1. Configure secrets (`.env`)

```bash
cp .env.example .env
```

Fill in:

| Variable | Where to get it |
|---|---|
| `COINDCX_API_KEY` / `COINDCX_API_SECRET` | CoinDCX → Profile → API Dashboard → Create key (enable trading permission; bind your IP). Not needed for paper mode. |
| `SUPABASE_URL` | Supabase → Project Settings → API → Project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | same page → service_role key. **Server-side only, never expose.** |
| `SUPABASE_ANON_KEY` | same page (only needed if you later let the frontend read Supabase directly) |
| `DATABASE_URL` | Supabase → Project Settings → Database → connection string (only for running migrations via psql) |
| `DASHBOARD_AUTH_SECRET` | generate: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` / `ALERT_WEBHOOK_URL` | optional alerting |

`.env` is gitignored. All secrets stay server-side; the dashboard only ever
holds the `DASHBOARD_AUTH_SECRET` you type into its login screen.

### 2. Create the database

Open the Supabase SQL editor, paste the contents of
`supabase/migrations/0001_init.sql`, and run it. (Or:
`psql "$DATABASE_URL" -f supabase/migrations/0001_init.sql`.)

RLS is enabled with **no** anon policies, so the anon key can read nothing;
all frontend reads go through the backend API. Optional read-only anon
policies are included, commented out, at the bottom of the migration.

### 3. Backend

```bash
cd backend
python -m venv ../.venv           # if you don't already have one
../.venv/Scripts/pip install -r requirements.txt      # Windows
# ../.venv/bin/pip install -r requirements.txt        # macOS/Linux
../.venv/Scripts/python -m uvicorn app.main:app --port 8000
```

The engine boots in **paper mode and idle** — the scanner runs (so the
dashboard fills up) but no entries are taken until you press
**Start trading** in the dashboard (or `POST /api/control/start`).

### 4. Frontend

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173  (proxies /api and /ws to :8000)
```

Log in with your `DASHBOARD_AUTH_SECRET`.

### 5. Run the tests

```bash
cd backend
../.venv/Scripts/python -m pytest
```

Covers the indicator math and, most importantly, the RiskManager sizing:
1%-of-equity risk, notional capping, loss-streak/drawdown halts, and the
fee/slippage EV gate.

## Paper vs live

* **Paper (default):** simulated fills against live prices — entry pays the
  estimated slippage and taker fee both ways, so paper PnL is deliberately
  pessimistic. Trades journal to Supabase with `mode='paper'`.
* **Live:** requires **all** of:
  1. `TRADING_MODE=live` in `.env` (server restart),
  2. valid CoinDCX API keys,
  3. clicking the PAPER/LIVE toggle and typing `I UNDERSTAND THE RISKS`,
  4. no open positions at the moment of switching.

  Equity is then read from your real CoinDCX balance and orders are placed
  as market orders with idempotent client ids, status polling, and
  partial-fill cleanup.

The **KILL SWITCH** in the dashboard header market-closes every open
position and blocks all trading until you explicitly reset it.

## Backtesting

Replays historical 1m candles (resampled to 5m/15m/1h) through the *exact
same* `signal_engine` and `RiskManager` used live — no lookahead; when a
candle touches both stop and target, the stop fills first (pessimistic).

```bash
cd backend
../.venv/Scripts/python -m app.backtest.run --pair B-PEPE_USDT --days 3
../.venv/Scripts/python -m app.backtest.run --pair B-PEPE_USDT --days 7 --save   # persist to Supabase
```

Outputs win rate, average R, profit factor, max drawdown, and the trade
list; `--save` stores the run (params + equity curve + trades) in the
`backtest_runs` table.

## API surface

All under `/api`, bearer-authenticated. `GET /status`,
`GET /scanner/candidates`, `GET /positions`, `POST /positions/close`,
`GET /journal`, `GET /signals`, `GET /pnl`, `GET /market/candles`,
`GET|PUT /config`, `POST /control/{start|stop|kill|reset-kill|mode}`,
plus the `/ws?token=` WebSocket streaming scanner/position/trade/status
events.

## Operational notes

* **Rate limits:** all CoinDCX calls go through jittered exponential backoff
  honoring `Retry-After`; market data is cached with short TTLs and the
  scanner depth-checks at most 25 symbols per cycle.
* **Config:** every threshold is editable live in the Config tab and
  persists to the Supabase `config` table (reloaded on startup).
* **Quote volume caveat:** CoinDCX tickers report base-unit volume; the
  scanner computes quote volume as `volume × last_price`.
* **WebSocket market data:** CoinDCX's socket streams are not required —
  the system polls REST with caching/backoff by design; swap
  `MarketDataService` internals if you want push feeds.
* **Timezone:** daily loss caps roll over at UTC midnight.
* **EV gate honesty:** the pre-trade check computes
  `EV = p·(reward − costs) − (1−p)·(risk + costs)` with
  `costs = round-trip taker fees + estimated slippage`. If your fee tier is
  high and the ATR stop is tight (costs rival the 1% risk), it will veto
  every trade — that is the gate working, not a bug. Set `taker_fee_pct`
  to your real tier and tune `assumed_win_rate` conservatively from your
  own paper/backtest stats.
