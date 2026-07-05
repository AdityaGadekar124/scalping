import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { fmt, fmtPct, fmtDuration } from '../chartMath.js';
import EquityCurve from './EquityCurve.jsx';

export default function JournalView({ refreshKey }) {
  const [trades, setTrades] = useState([]);
  const [equity, setEquity] = useState([]);
  const [mode, setMode] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const q = mode ? `?mode=${mode}` : '';
        const [j, p] = await Promise.all([api.get(`/journal${q}`), api.get('/pnl')]);
        if (cancelled) return;
        setTrades(j.trades || []);
        setEquity(p.equity_history || []);
        setError('');
      } catch (e) {
        if (!cancelled) setError(e.message);
      }
    })();
    return () => { cancelled = true; };
  }, [refreshKey, mode]);

  return (
    <>
      <section className="panel">
        <h3>Cumulative equity</h3>
        <EquityCurve history={equity} />
      </section>

      <section className="panel">
        <h3>
          Trade journal
          <span style={{ float: 'right' }}>
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="">all modes</option>
              <option value="paper">paper</option>
              <option value="live">live</option>
            </select>
          </span>
        </h3>
        {error && (
          <div className="sub">
            Journal unavailable ({error}) — is Supabase configured in .env?
          </div>
        )}
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Opened</th>
                <th>Market</th>
                <th>Mode</th>
                <th>Status</th>
                <th>Entry</th>
                <th>Exit</th>
                <th>PnL</th>
                <th>R</th>
                <th>Fees</th>
                <th>Duration</th>
                <th>Exit reason</th>
                <th>Entry reasons</th>
              </tr>
            </thead>
            <tbody>
              {trades.length === 0 && !error && (
                <tr><td colSpan={12} className="empty">No journaled trades yet.</td></tr>
              )}
              {trades.map((t) => (
                <tr key={t.id}>
                  <td>{new Date(t.created_at).toLocaleString()}</td>
                  <td><strong>{t.market || t.pair}</strong></td>
                  <td>{t.mode}</td>
                  <td>{t.status}</td>
                  <td>{fmt(t.entry_price)}</td>
                  <td>{fmt(t.exit_price)}</td>
                  <td className={(t.pnl_absolute ?? 0) >= 0 ? 'num-up' : 'num-down'}>
                    {t.pnl_absolute != null ? `${fmt(t.pnl_absolute, 4)} (${fmtPct(t.pnl_pct)})` : '—'}
                  </td>
                  <td className={(t.r_multiple ?? 0) >= 0 ? 'num-up' : 'num-down'}>
                    {t.r_multiple != null ? `${Number(t.r_multiple).toFixed(2)}R` : '—'}
                  </td>
                  <td>{fmt(t.fees, 4)}</td>
                  <td>{fmtDuration(t.duration_seconds)}</td>
                  <td>{t.exit_reason || '—'}</td>
                  <td>{summarizeReasons(t.entry_signal_reasons)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

function summarizeReasons(reasons) {
  if (!reasons) return '—';
  const parts = [];
  if (reasons.htf_trend) parts.push('HTF trend');
  if (reasons.pullback_pct != null) parts.push(`pullback ${reasons.pullback_pct}%`);
  const trig = reasons.triggers || {};
  if (trig.volume_spike) parts.push('vol spike');
  if (trig.rsi_cross_50) parts.push('RSI>50');
  if (trig.bullish_engulfing) parts.push('engulfing');
  return parts.length ? parts.join(' · ') : '—';
}
