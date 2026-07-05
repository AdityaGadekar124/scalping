import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { fmt, fmtPct } from '../chartMath.js';
import EquityCurve from './EquityCurve.jsx';

export default function RiskDashboard({ status, positions, refreshKey }) {
  const [equity, setEquity] = useState([]);

  useEffect(() => {
    api.get('/pnl')
      .then((d) => setEquity(d.equity_history || []))
      .catch(() => {});
  }, [refreshKey]);

  if (!status) return <div className="empty">Loading…</div>;

  const exposure = positions.reduce((s, p) => s + (p.remaining_size * (p.last_price || p.entry_price)), 0);
  const capLeft = Math.max(0, status.max_positions - status.open_positions);

  return (
    <>
      <div className="tiles">
        <Tile label="Current equity" value={fmt(status.equity, 2)} />
        <Tile
          label="Daily PnL"
          value={fmt(status.daily_pnl, 2)}
          tone={status.daily_pnl >= 0 ? 'up' : 'down'}
          hint={fmtPct(-status.daily_drawdown_pct !== 0 ? -status.daily_drawdown_pct : 0)}
        />
        <Tile
          label="Consecutive losses"
          value={String(status.consecutive_losses)}
          tone={status.consecutive_losses > 0 ? 'down' : undefined}
          hint={`halts at ${statusCap(status)}`}
        />
        <Tile
          label="Daily cap status"
          value={status.halted ? 'HALTED' : 'OK'}
          tone={status.halted ? 'down' : 'up'}
          hint={status.halted ? status.halt_reason : 'within limits'}
        />
        <Tile
          label="Open exposure"
          value={fmt(exposure, 2)}
          hint={`${status.open_positions}/${status.max_positions} positions · ${capLeft} slot(s) free`}
        />
        <Tile label="Mode" value={status.mode.toUpperCase()}
              tone={status.mode === 'live' ? 'down' : undefined}
              hint={status.journaling ? 'journaling to Supabase' : 'journal OFF (logs only)'} />
      </div>

      <section className="panel">
        <h3>Equity curve</h3>
        <EquityCurve history={equity} />
      </section>
    </>
  );
}

function statusCap(status) {
  // The exact cap lives in config; show the halt reason once tripped.
  return status.halted ? 'tripped' : 'configured limit';
}

function Tile({ label, value, hint, tone }) {
  return (
    <div className="tile">
      <div className="label">{label}</div>
      <div className={`value ${tone === 'up' ? 'num-up' : tone === 'down' ? 'num-down' : ''}`}>
        {value}
      </div>
      {hint && <div className="hint">{hint}</div>}
    </div>
  );
}
