import { fmt, fmtPct } from '../chartMath.js';

const GATE_LABELS = {
  change_24h: '24h%',
  quote_volume: 'Vol',
  spread: 'Spread',
  slippage: 'Slip',
};

export default function ScannerTable({ candidates, selectedPair, onSelect, scannedAt }) {
  return (
    <section className="panel">
      <h3>
        Live scanner{' '}
        {scannedAt && (
          <span className="sub">— last scan {new Date(scannedAt).toLocaleTimeString()}</span>
        )}
      </h3>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>Market</th>
              <th>Last</th>
              <th>24h</th>
              <th>Quote vol</th>
              <th>Spread</th>
              <th>Slip est.</th>
              <th>Liquidity</th>
              <th>Gates</th>
            </tr>
          </thead>
          <tbody>
            {candidates.length === 0 && (
              <tr><td colSpan={9} className="empty">
                No candidates passing filters — the scanner updates automatically.
              </td></tr>
            )}
            {candidates.map((c, i) => (
              <tr key={c.pair}
                  className={`clickable ${c.pair === selectedPair ? 'selected' : ''}`}
                  onClick={() => onSelect(c.pair)}>
                <td>{i + 1}</td>
                <td><strong>{c.market}</strong></td>
                <td>{fmt(c.last_price)}</td>
                <td className={c.change_24h >= 0 ? 'num-up' : 'num-down'}>
                  {fmtPct(c.change_24h)}
                </td>
                <td>{fmt(c.quote_volume, 0)}</td>
                <td>{c.spread_pct != null ? `${c.spread_pct.toFixed(3)}%` : '—'}</td>
                <td>{c.slippage_pct != null ? `${c.slippage_pct.toFixed(3)}%` : '—'}</td>
                <td>{fmt(c.liquidity_score, 0)}</td>
                <td>
                  {Object.entries(c.gates || {}).map(([k, v]) => (
                    <span key={k} className={`gate ${v ? 'gate-pass' : 'gate-fail'}`}>
                      {GATE_LABELS[k] || k}
                    </span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
