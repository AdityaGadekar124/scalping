import { useEffect, useRef } from 'react';
import { createChart } from 'lightweight-charts';

// Single-series equity area chart (series slot 1 blue on the dark surface).
export default function EquityCurve({ history }) {
  const ref = useRef(null);
  const chartRef = useRef(null);
  const seriesRef = useRef(null);

  useEffect(() => {
    const el = ref.current;
    const chart = createChart(el, {
      height: 220,
      layout: { background: { color: '#1a1a19' }, textColor: '#898781' },
      grid: {
        vertLines: { color: '#2c2c2a' },
        horzLines: { color: '#2c2c2a' },
      },
      rightPriceScale: { borderColor: '#2c2c2a' },
      timeScale: { borderColor: '#2c2c2a', timeVisible: true },
    });
    seriesRef.current = chart.addAreaSeries({
      lineColor: '#3987e5',
      lineWidth: 2,
      topColor: 'rgba(57, 135, 229, 0.25)',
      bottomColor: 'rgba(57, 135, 229, 0.02)',
    });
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

  useEffect(() => {
    if (!seriesRef.current) return;
    // Dedup identical timestamps (lightweight-charts requires ascending unique times).
    const rows = [];
    let lastT = 0;
    for (const h of history || []) {
      const t = Math.floor(Date.parse(h.recorded_at) / 1000);
      if (!Number.isFinite(t) || t <= lastT) continue;
      rows.push({ time: t, value: Number(h.equity) });
      lastT = t;
    }
    seriesRef.current.setData(rows);
    chartRef.current?.timeScale().fitContent();
  }, [history]);

  return (
    <>
      <div ref={ref} />
      {(!history || history.length === 0) && (
        <div className="empty">No equity history yet — it appends after each closed trade.</div>
      )}
    </>
  );
}
