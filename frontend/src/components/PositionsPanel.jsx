import { api } from '../api.js';
import { fmt, fmtPct, fmtDuration } from '../chartMath.js';

export default function PositionsPanel({ positions, onSelect, onClosed, onError }) {
  const close = async (pos) => {
    if (!window.confirm(`Market-close ${pos.market}?`)) return;
    try {
      await api.post('/positions/close', { position_id: pos.id });
      onClosed();
    } catch (e) {
      onError(`Close failed: ${e.message}`);
    }
  };

  return (
    <section className="panel">
      <h3>Open positions ({positions.length})</h3>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Market</th>
              <th>Mode</th>
              <th>Entry</th>
              <th>Last</th>
              <th>uPnL</th>
              <th>uR</th>
              <th>Stop</th>
              <th>Target</th>
              <th>Size</th>
              <th>Time in trade</th>
              <th>Trailing</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {positions.length === 0 && (
              <tr><td colSpan={12} className="empty">Flat — no open positions.</td></tr>
            )}
            {positions.map((p) => {
              const pnlPct = p.quote_size ? (p.unrealized_pnl / p.quote_size) * 100 : 0;
              return (
                <tr key={p.id} className="clickable" onClick={() => onSelect(p.pair)}>
                  <td><strong>{p.market}</strong></td>
                  <td>{p.mode}</td>
                  <td>{fmt(p.entry_price)}</td>
                  <td>{fmt(p.last_price)}</td>
                  <td className={p.unrealized_pnl >= 0 ? 'num-up' : 'num-down'}>
                    {fmt(p.unrealized_pnl, 4)} ({fmtPct(pnlPct)})
                  </td>
                  <td className={p.unrealized_r >= 0 ? 'num-up' : 'num-down'}>
                    {p.unrealized_r?.toFixed(2)}R
                  </td>
                  <td>{fmt(p.stop_price)}</td>
                  <td>{fmt(p.take_profit_price)}</td>
                  <td>{fmt(p.remaining_size, 6)}{p.partial_taken ? ' (partial out)' : ''}</td>
                  <td>{fmtDuration(p.duration_seconds)}</td>
                  <td>{p.trailing_active ? 'trailing' : '—'}</td>
                  <td>
                    <button onClick={(e) => { e.stopPropagation(); close(p); }}>
                      Close
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
