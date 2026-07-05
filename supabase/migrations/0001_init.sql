-- ============================================================
-- Trade journal schema for the CoinDCX scalper.
-- Run in the Supabase SQL editor, or:  psql "$DATABASE_URL" -f 0001_init.sql
-- ============================================================

create extension if not exists "pgcrypto";

-- ------------------------------------------------------------
-- trades: one row per trade, written at entry, updated at exit.
-- ------------------------------------------------------------
create table if not exists trades (
    id                    uuid primary key default gen_random_uuid(),
    created_at            timestamptz not null default now(),
    updated_at            timestamptz not null default now(),
    pair                  text        not null,          -- e.g. B-PEPE_USDT
    market                text        not null,          -- CoinDCX market symbol, e.g. PEPEUSDT
    side                  text        not null default 'buy' check (side in ('buy','sell')),
    mode                  text        not null check (mode in ('paper','live')),
    status                text        not null default 'open'
                          check (status in ('open','closed','stopped','time_exit','cancelled')),
    entry_price           numeric     not null,
    stop_price            numeric     not null,
    take_profit_price     numeric     not null,
    position_size         numeric     not null,          -- base-asset quantity
    quote_size            numeric     not null,          -- notional in quote currency
    risk_amount           numeric     not null,          -- equity at risk (quote)
    risk_pct              numeric     not null default 1.0,
    rr_target             numeric     not null,
    atr_at_entry          numeric,
    entry_signal_reasons  jsonb       not null default '{}'::jsonb,
    exit_price            numeric,
    exit_reason           text,                          -- stop_loss | take_profit | time_stop | trailing_stop | kill_switch | manual
    pnl_absolute          numeric,
    pnl_pct               numeric,
    r_multiple            numeric,
    fees                  numeric     not null default 0,
    slippage_estimate     numeric,
    duration_seconds      integer
);

create index if not exists idx_trades_pair       on trades (pair);
create index if not exists idx_trades_created_at on trades (created_at desc);
create index if not exists idx_trades_status     on trades (status);
create index if not exists idx_trades_mode       on trades (mode);

-- ------------------------------------------------------------
-- signals: every evaluated setup, whether acted on or not.
-- ------------------------------------------------------------
create table if not exists signals (
    id                  uuid primary key default gen_random_uuid(),
    created_at          timestamptz not null default now(),
    pair                text        not null,
    timeframe_snapshot  jsonb       not null default '{}'::jsonb,  -- HTF/MTF/LTF state
    passed_gates        jsonb       not null default '{}'::jsonb,
    rejected_reason     text,
    acted_on            boolean     not null default false
);

create index if not exists idx_signals_pair       on signals (pair);
create index if not exists idx_signals_created_at on signals (created_at desc);

-- ------------------------------------------------------------
-- scanner_candidates: snapshot of each scan cycle's survivors.
-- ------------------------------------------------------------
create table if not exists scanner_candidates (
    id               uuid primary key default gen_random_uuid(),
    scanned_at       timestamptz not null default now(),
    pair             text        not null,
    change_24h       numeric,
    quote_volume     numeric,
    spread_pct       numeric,
    liquidity_score  numeric,
    gates_passed     jsonb       not null default '{}'::jsonb
);

create index if not exists idx_scanner_scanned_at on scanner_candidates (scanned_at desc);
create index if not exists idx_scanner_pair       on scanner_candidates (pair);

-- ------------------------------------------------------------
-- equity_history: appended after every trade close.
-- ------------------------------------------------------------
create table if not exists equity_history (
    id                  uuid primary key default gen_random_uuid(),
    recorded_at         timestamptz not null default now(),
    equity              numeric     not null,
    daily_pnl           numeric     not null default 0,
    consecutive_losses  integer     not null default 0,
    mode                text        not null check (mode in ('paper','live'))
);

create index if not exists idx_equity_recorded_at on equity_history (recorded_at desc);
create index if not exists idx_equity_mode        on equity_history (mode);

-- ------------------------------------------------------------
-- config: key/value store for live-editable strategy thresholds.
-- ------------------------------------------------------------
create table if not exists config (
    key         text primary key,
    value       jsonb       not null,
    updated_at  timestamptz not null default now()
);

-- ------------------------------------------------------------
-- backtest_runs: optional persistence of backtester output.
-- ------------------------------------------------------------
create table if not exists backtest_runs (
    id             uuid primary key default gen_random_uuid(),
    created_at     timestamptz not null default now(),
    pair           text        not null,
    interval_days  integer,
    params         jsonb       not null default '{}'::jsonb,
    total_trades   integer,
    win_rate       numeric,
    avg_r          numeric,
    profit_factor  numeric,
    max_drawdown   numeric,
    equity_curve   jsonb       not null default '[]'::jsonb,
    trades         jsonb       not null default '[]'::jsonb
);

-- ------------------------------------------------------------
-- updated_at trigger for trades
-- ------------------------------------------------------------
create or replace function set_updated_at()
returns trigger as $$
begin
    new.updated_at = now();
    return new;
end;
$$ language plpgsql;

drop trigger if exists trg_trades_updated_at on trades;
create trigger trg_trades_updated_at
    before update on trades
    for each row execute function set_updated_at();

-- ------------------------------------------------------------
-- Row Level Security.
-- The backend uses the SERVICE ROLE key, which bypasses RLS.
-- With RLS enabled and no policies, anon/authenticated clients
-- can read nothing — all frontend reads go through the backend.
-- ------------------------------------------------------------
alter table trades             enable row level security;
alter table signals            enable row level security;
alter table scanner_candidates enable row level security;
alter table equity_history     enable row level security;
alter table config             enable row level security;
alter table backtest_runs      enable row level security;

-- OPTIONAL: uncomment to let the frontend read the journal directly
-- with the anon key (read-only). Leave commented to keep everything
-- behind the backend API.
-- create policy "anon read trades"  on trades         for select to anon using (true);
-- create policy "anon read equity"  on equity_history for select to anon using (true);
-- create policy "anon read signals" on signals        for select to anon using (true);
