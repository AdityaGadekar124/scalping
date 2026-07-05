import { useEffect, useRef, useState } from 'react';
import { createChart, CrosshairMode } from 'lightweight-charts';
import { api } from '../api.js';
import { emaSeries, vwapSeries, fmt } from '../chartMath.js';

const INTERVALS = ['1m', '5m', '15m', '1h'];
const REFRESH_MS = 15000;

// Validated dark-surface palette (see theme.css)
const COLORS = {
  up: '#0ca30c',
  down: '#d03b3b',
  ema20: '#3987e5',
  ema50: '#199e70',
  vwap: '#c98500',
  grid: '#2c2c2a',
  text: '#898781',
  volume: 'rgba(137, 135, 129, 0.35)',
};

export default function ChartView({ pair, positions }) {
  const containerRef = useRef(null);
  const chartRef = useRef(null);
  const seriesRef = useRef({});
  const priceLinesRef = useRef([]);
  const [interval_, setInterval_] = useState('1m');
  const [latest, setLatest] = useState(null);

  // Build the chart once.
  useEffect(() => {
    const el = containerRef.current;
    const chart = createChart(el, {
      height: 420,
      layout: { background: { color: '#1a1a19' }, textColor: COLORS.text },
      grid: {
        vertLines: { color: COLORS.grid },
        horzLines: { color: COLORS.grid },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: COLORS.grid },
      timeScale: { borderColor: COLORS.grid, timeVisible: true, secondsVisible: false },
    });
    const candles = chart.addCandlestickSeries({
      upColor: COLORS.up, downColor: COLORS.down,
      wickUpColor: COLORS.up, wickDownColor: COLORS.down,
      borderVisible: false,
    });
    const volume = chart.addHistogramSeries({
      priceFormat: { type: 'volume' },
      priceScaleId: 'vol',
      color: COLORS.volume,
    });
    chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    const mkLine = (color) =>
      chart.addLineSeries({ color, lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
    seriesRef.current = {
      candles,
      volume,
      ema20: mkLine(COLORS.ema20),
      ema50: mkLine(COLORS.ema50),
      vwap: mkLine(COLORS.vwap),
    };
    chartRef.current = chart;

    const resize = () => chart.applyOptions({ width: el.clientWidth });
    resize();
    const obs = new ResizeObserver(resize);
    obs.observe(el);
    return () => {
      obs.disconnect();
      chart.remove();
    };
  }, []);

  // Load + refresh candles.
  useEffect(() => {
    if (!pair) return undefined;
    let cancelled = false;

    const load = async () => {
      try {
        const { candles } = await api.get(
          `/market/candles?pair=${encodeURIComponent(pair)}&interval=${interval_}&limit=180`,
        );
        if (cancelled || !candles) return;
        const rows = candles.map((c) => ({ ...c, time: Math.floor(c.time / 1000) }));
        const s = seriesRef.current;
        s.candles.setData(rows);
        s.volume.setData(rows.map((c) => ({
          time: c.time,
          value: c.volume,
          color: c.close >= c.open ? 'rgba(12,163,12,0.3)' : 'rgba(208,59,59,0.3)',
        })));
        s.ema20.setData(emaSeries(rows, 20));
        s.ema50.setData(emaSeries(rows, 50));
        s.vwap.setData(vwapSeries(rows));
        setLatest(rows[rows.length - 1] ?? null);
      } catch {
        /* transient — next tick retries */
      }
    };

    load();
    const t = window.setInterval(load, REFRESH_MS);
    return () => {
      cancelled = true;
      window.clearInterval(t);
    };
  }, [pair, interval_]);

  // Mark entry / stop / TP for an open position on this pair.
  useEffect(() => {
    const s = seriesRef.current;
    if (!s.candles) return;
    priceLinesRef.current.forEach((l) => s.candles.removePriceLine(l));
    priceLinesRef.current = [];
    const pos = (positions || []).find((p) => p.pair === pair);
    if (!pos) return;
    const mk = (price, color, title) =>
      s.candles.createPriceLine({ price, color, title, lineWidth: 1, lineStyle: 2 });
    priceLinesRef.current = [
      mk(pos.entry_price, COLORS.ema20, 'entry'),
      mk(pos.stop_price, COLORS.down, 'stop'),
      mk(pos.take_profit_price, COLORS.up, 'target'),
    ];
  }, [positions, pair, latest]);

  return (
    <section className="panel">
      <h3>
        {pair ? `Chart — ${pair}` : 'Chart'}
        <span style={{ float: 'right' }}>
          {INTERVALS.map((iv) => (
            <button key={iv}
                    style={{ marginLeft: 6, padding: '3px 10px', fontSize: 12 }}
                    className={iv === interval_ ? 'active' : ''}
                    onClick={() => setInterval_(iv)}
                    disabled={iv === interval_}>
              {iv}
            </button>
          ))}
        </span>
      </h3>
      <div className="chart-legend">
        <span className="chip"><span className="swatch" style={{ background: COLORS.ema20 }} />EMA 20</span>
        <span className="chip"><span className="swatch" style={{ background: COLORS.ema50 }} />EMA 50</span>
        <span className="chip"><span className="swatch" style={{ background: COLORS.vwap }} />VWAP</span>
        {latest && (
          <span className="sub">
            O {fmt(latest.open)} · H {fmt(latest.high)} · L {fmt(latest.low)} · C {fmt(latest.close)}
          </span>
        )}
      </div>
      <div className="chart-box" ref={containerRef} />
      {!pair && <div className="empty">Select a coin in the scanner to load its chart.</div>}
    </section>
  );
}
