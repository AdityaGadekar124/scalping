import { useEffect, useState } from 'react';
import { api } from '../api.js';

// Grouped, live-editable strategy thresholds. Saved values persist to the
// Supabase config table via the backend.
const GROUPS = [
  {
    title: 'Universe scanner',
    fields: [
      ['min_change_24h_pct', '24h change floor (%)'],
      ['min_quote_volume', '24h quote volume floor'],
      ['max_spread_pct', 'Max spread (%)'],
      ['max_slippage_pct', 'Max est. slippage (%)'],
      ['scanner_interval_sec', 'Scan interval (s)'],
      ['scanner_top_n', 'Top N candidates'],
    ],
  },
  {
    title: 'Trend & pullback',
    fields: [
      ['ema_fast', 'EMA fast period'],
      ['ema_slow', 'EMA slow period'],
      ['min_ema_slope_pct', 'Min EMA slope (%/bar)'],
      ['min_retrace_pct', 'Min retrace (%)'],
      ['max_retrace_pct', 'Max retrace (%)'],
      ['support_tolerance_pct', 'Support tolerance (%)'],
    ],
  },
  {
    title: 'Entry trigger (1m)',
    fields: [
      ['rsi_period', 'RSI period'],
      ['volume_ma_period', 'Volume MA period'],
      ['volume_spike_mult', 'Volume spike ×'],
      ['min_triggers', 'Min triggers'],
    ],
  },
  {
    title: 'Risk management',
    fields: [
      ['risk_pct', 'Risk per trade (%)'],
      ['atr_period', 'ATR period'],
      ['atr_stop_mult', 'ATR stop ×'],
      ['rr_target', 'R:R target'],
      ['partial_tp_fraction', 'Partial TP fraction'],
      ['trailing_atr_mult', 'Trailing ATR ×'],
      ['time_stop_minutes', 'Time stop (min)'],
      ['max_concurrent_positions', 'Max concurrent positions'],
      ['max_consecutive_losses', 'Max consecutive losses'],
      ['max_daily_drawdown_pct', 'Max daily drawdown (%)'],
      ['taker_fee_pct', 'Taker fee (%)'],
      ['assumed_win_rate', 'Assumed win rate (EV gate)'],
      ['min_notional_quote', 'Min notional'],
    ],
  },
];

export default function ConfigPanel({ onError, onSaved }) {
  const [config, setConfig] = useState(null);
  const [draft, setDraft] = useState({});
  const [busy, setBusy] = useState(false);

  const load = () =>
    api.get('/config')
      .then((d) => { setConfig(d.config); setDraft({}); })
      .catch((e) => onError(`Config load failed: ${e.message}`));

  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  if (!config) return <div className="empty">Loading config…</div>;

  const dirty = Object.keys(draft).length > 0;

  const save = async () => {
    setBusy(true);
    try {
      const patch = {};
      for (const [k, v] of Object.entries(draft)) {
        const parsed = Number(v);
        patch[k] = Number.isFinite(parsed) && v !== '' ? parsed : v;
      }
      const res = await api.put('/config', patch);
      setConfig(res.config);
      setDraft({});
      onSaved(`Saved ${Object.keys(res.changed).length} change(s).`);
    } catch (e) {
      onError(`Save failed: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {GROUPS.map((g) => (
        <section className="panel" key={g.title}>
          <h3>{g.title}</h3>
          <div className="config-grid">
            {g.fields.map(([key, label]) => (
              <div className="config-field" key={key}>
                <label htmlFor={`cfg-${key}`}>{label}</label>
                <input
                  id={`cfg-${key}`}
                  value={draft[key] ?? String(config[key])}
                  onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
                />
              </div>
            ))}
          </div>
        </section>
      ))}
      <div style={{ display: 'flex', gap: 10 }}>
        <button className="btn-start" onClick={save} disabled={!dirty || busy}>
          {busy ? 'Saving…' : 'Save changes'}
        </button>
        <button onClick={load} disabled={busy}>Discard</button>
        <span className="sub" style={{ alignSelf: 'center' }}>
          Changes apply immediately to the running engine and persist to Supabase.
        </span>
      </div>
    </>
  );
}
