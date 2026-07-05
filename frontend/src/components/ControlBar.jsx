import { useState } from 'react';
import { api } from '../api.js';
import { fmt } from '../chartMath.js';

const CONFIRM_PHRASE = 'I UNDERSTAND THE RISKS';

const STATE_LABEL = {
  active: 'TRADING ACTIVE',
  stopped: 'STOPPED',
  halted: 'DAILY HALT',
  kill_switched: 'KILL SWITCHED',
};
const STATE_CLASS = {
  active: 'state-active',
  stopped: 'state-stopped',
  halted: 'state-halted',
  kill_switched: 'state-kill',
};

export default function ControlBar({ status, onAction, onError }) {
  const [modal, setModal] = useState(null); // 'live' | 'kill'
  const [phrase, setPhrase] = useState('');
  const [busy, setBusy] = useState(false);

  const state = status?.state ?? 'stopped';
  const mode = status?.mode ?? 'paper';

  const run = async (fn) => {
    setBusy(true);
    try {
      await fn();
      onAction();
    } catch (e) {
      onError(`Error: ${e.message}`);
    } finally {
      setBusy(false);
      setModal(null);
      setPhrase('');
    }
  };

  const toggleMode = () => {
    if (mode === 'paper') {
      setModal('live');
    } else {
      run(() => api.post('/control/mode', { mode: 'paper' }));
    }
  };

  return (
    <header className="controlbar">
      <span className="title">CoinDCX Scalper</span>

      <span className={`state-pill ${STATE_CLASS[state] || 'state-stopped'}`}>
        <span className="dot" />
        {STATE_LABEL[state] || state}
      </span>

      <button className={`mode-pill ${mode === 'live' ? 'mode-live' : 'mode-paper'}`}
              onClick={toggleMode} disabled={busy}
              title="Toggle paper/live (live requires confirmation)">
        {mode === 'live' ? 'LIVE' : 'PAPER'}
      </button>

      {status && (
        <span className="sub">
          Equity <strong>{fmt(status.equity, 2)}</strong>
          {' · '}Daily PnL{' '}
          <strong className={status.daily_pnl >= 0 ? 'num-up' : 'num-down'}>
            {fmt(status.daily_pnl, 2)}
          </strong>
          {status.halted && <span className="num-down"> · {status.halt_reason}</span>}
        </span>
      )}

      <span className="spacer" />

      {state === 'active' ? (
        <button className="btn-stop" disabled={busy}
                onClick={() => run(() => api.post('/control/stop'))}>
          Stop entries
        </button>
      ) : (
        <button className="btn-start" disabled={busy || state === 'kill_switched'}
                onClick={() => run(() => api.post('/control/start'))}>
          Start trading
        </button>
      )}

      {state === 'kill_switched' ? (
        <button disabled={busy} onClick={() => run(() => api.post('/control/reset-kill'))}>
          Reset kill switch
        </button>
      ) : (
        <button className="btn-kill" disabled={busy} onClick={() => setModal('kill')}>
          ⛔ KILL SWITCH
        </button>
      )}

      {modal === 'kill' && (
        <Modal
          title="Engage kill switch?"
          onClose={() => setModal(null)}
          footer={
            <>
              <button onClick={() => setModal(null)}>Cancel</button>
              <button className="btn-kill" disabled={busy}
                      onClick={() => run(() => api.post('/control/kill'))}>
                FLATTEN ALL &amp; HALT
              </button>
            </>
          }
        >
          <p>
            This immediately market-closes <strong>every open position</strong> and
            halts all trading until you reset the switch.
          </p>
        </Modal>
      )}

      {modal === 'live' && (
        <Modal
          title="Enable LIVE trading?"
          onClose={() => setModal(null)}
          footer={
            <>
              <button onClick={() => setModal(null)}>Cancel</button>
              <button className="btn-kill" disabled={busy || phrase !== CONFIRM_PHRASE}
                      onClick={() =>
                        run(() => api.post('/control/mode', { mode: 'live', confirm_phrase: phrase }))}>
                Enable LIVE
              </button>
            </>
          }
        >
          <p>
            Live mode places <strong>real orders with real money</strong> on CoinDCX.
            Requires <code>TRADING_MODE=live</code> in the server&apos;s .env
            <em> and</em> typing the phrase below. Losses are yours alone.
          </p>
          <p>
            Type exactly: <code>{CONFIRM_PHRASE}</code>
          </p>
          <input style={{ width: '100%' }} value={phrase}
                 onChange={(e) => setPhrase(e.target.value)}
                 placeholder={CONFIRM_PHRASE} />
        </Modal>
      )}
    </header>
  );
}

function Modal({ title, children, footer, onClose }) {
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>{title}</h3>
        {children}
        <div className="row">{footer}</div>
      </div>
    </div>
  );
}
