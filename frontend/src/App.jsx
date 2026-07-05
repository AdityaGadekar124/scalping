import { useCallback, useEffect, useRef, useState } from 'react';
import { api, getToken, setToken, clearToken, wsUrl } from './api.js';
import ControlBar from './components/ControlBar.jsx';
import ScannerTable from './components/ScannerTable.jsx';
import ChartView from './components/ChartView.jsx';
import PositionsPanel from './components/PositionsPanel.jsx';
import JournalView from './components/JournalView.jsx';
import RiskDashboard from './components/RiskDashboard.jsx';
import ConfigPanel from './components/ConfigPanel.jsx';

const TABS = ['Dashboard', 'Journal', 'Risk', 'Config'];

export default function App() {
  const [authed, setAuthed] = useState(false);
  const [status, setStatus] = useState(null);
  const [candidates, setCandidates] = useState([]);
  const [positions, setPositions] = useState([]);
  const [selectedPair, setSelectedPair] = useState(null);
  const [tab, setTab] = useState('Dashboard');
  const [toast, setToast] = useState(null);
  const [journalRefresh, setJournalRefresh] = useState(0);
  const wsRef = useRef(null);

  const showToast = useCallback((msg) => {
    setToast(msg);
    window.clearTimeout(showToast._t);
    showToast._t = window.setTimeout(() => setToast(null), 5000);
  }, []);

  const handleUnauthorized = useCallback(() => {
    clearToken();
    setAuthed(false);
  }, []);

  const refreshStatus = useCallback(async () => {
    try {
      setStatus(await api.get('/status'));
    } catch (e) {
      if (e.unauthorized) handleUnauthorized();
    }
  }, [handleUnauthorized]);

  // ---- WebSocket: live updates ----
  useEffect(() => {
    if (!authed) return undefined;
    let closed = false;
    let ws;
    let pingTimer;

    const connect = () => {
      ws = new WebSocket(wsUrl());
      wsRef.current = ws;
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.status) setStatus(msg.status);
        switch (msg.type) {
          case 'scanner_update':
            setCandidates(msg.candidates || []);
            break;
          case 'positions_update':
            setPositions(msg.positions || []);
            break;
          case 'trade_opened':
            setPositions((prev) => [...prev.filter((p) => p.id !== msg.position.id), msg.position]);
            showToast(`Opened ${msg.position.market} @ ${msg.position.entry_price}`);
            break;
          case 'trade_closed':
            setPositions((prev) => prev.filter((p) => p.id !== msg.position_id));
            setJournalRefresh((n) => n + 1);
            showToast(
              `Closed ${msg.pair} (${msg.reason}) PnL ${Number(msg.pnl).toFixed(4)} · ${Number(msg.r_multiple).toFixed(2)}R`,
            );
            break;
          case 'engine_status':
            setStatus(msg.status);
            break;
          default:
            break;
        }
      };
      ws.onclose = () => {
        if (!closed) setTimeout(connect, 2500);
      };
      pingTimer = window.setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send('ping');
      }, 25000);
    };
    connect();
    refreshStatus();
    api.get('/scanner/candidates').then((d) => setCandidates(d.candidates || [])).catch(() => {});
    api.get('/positions').then((d) => setPositions(d.positions || [])).catch(() => {});

    return () => {
      closed = true;
      window.clearInterval(pingTimer);
      if (ws) ws.close();
    };
  }, [authed, refreshStatus, showToast]);

  useEffect(() => {
    if (!selectedPair && candidates.length > 0) setSelectedPair(candidates[0].pair);
  }, [candidates, selectedPair]);

  if (!authed) {
    return <Login onSuccess={() => setAuthed(true)} />;
  }

  return (
    <div className="app">
      <ControlBar status={status} onAction={refreshStatus} onError={showToast} />
      <nav className="tabs">
        {TABS.map((t) => (
          <button key={t} className={t === tab ? 'active' : ''} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </nav>
      <main className="content">
        <div className="disclaimer">
          <strong>High-risk software.</strong> Automated crypto scalping can lose money
          quickly, including your entire capital. Nothing here is financial advice.
          Paper-trade extensively and only ever risk funds you can afford to lose.
        </div>
        {tab === 'Dashboard' && (
          <>
            <PositionsPanel positions={positions} onSelect={setSelectedPair} onClosed={refreshStatus} onError={showToast} />
            <div className="grid-2">
              <ChartView pair={selectedPair} positions={positions} />
              <ScannerTable
                candidates={candidates}
                selectedPair={selectedPair}
                onSelect={setSelectedPair}
                scannedAt={status?.last_scan_at}
              />
            </div>
          </>
        )}
        {tab === 'Journal' && <JournalView refreshKey={journalRefresh} />}
        {tab === 'Risk' && <RiskDashboard status={status} positions={positions} refreshKey={journalRefresh} />}
        {tab === 'Config' && <ConfigPanel onError={showToast} onSaved={showToast} />}
      </main>
      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}

function Login({ onSuccess }) {
  const [value, setValue] = useState(getToken());
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    setToken(value.trim());
    try {
      await api.get('/status');
      onSuccess();
    } catch (err) {
      setError(err.unauthorized ? 'Invalid token.' : `Backend unreachable: ${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <form className="login-card" onSubmit={submit}>
        <h2>CoinDCX Momentum Scalper</h2>
        <p className="sub">
          Enter the dashboard secret (<code>DASHBOARD_AUTH_SECRET</code> from the
          server&apos;s <code>.env</code>).
        </p>
        <input
          type="password"
          placeholder="dashboard secret"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          autoFocus
        />
        {error && <div className="error">{error}</div>}
        <button type="submit" disabled={busy || !value.trim()}>
          {busy ? 'Checking…' : 'Unlock dashboard'}
        </button>
        <div className="disclaimer" style={{ marginTop: 16 }}>
          <strong>Disclaimer:</strong> automated scalping is high-risk and may lose
          your capital. Default mode is PAPER; live trading requires explicit
          multi-step confirmation.
        </div>
      </form>
    </div>
  );
}
