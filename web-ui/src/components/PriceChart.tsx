import { createChart, CrosshairMode, LineStyle, type IChartApi, type IPriceLine, type ISeriesApi, type MouseEventParams, type Time } from "lightweight-charts";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import { cls, num, pct } from "../lib/format";
import { useFetch, useStored } from "../lib/hooks";
import { Icon } from "./Icon";

const RANGES: [string, number][] = [["1M", 22], ["3M", 66], ["6M", 130], ["1Y", 252], ["3Y", 756], ["5Y", 1260], ["Max", 0]];
type Bar = { time: string; open: number; high: number; low: number; close: number };

export type Level = { price: number; label: string; kind: "entry" | "stop" | "target" | "trigger" };
const LEVEL_COLOR: Record<Level["kind"], string> = { entry: "#000000", stop: "#c90c2c", target: "#1d9c1e", trigger: "#ff4400" };

type Tool = "cursor" | "hline" | "trend" | "measure";
type Drawing = { kind: "hline"; price: number } | { kind: "trend"; a: { time: string; price: number }; b: { time: string; price: number } };
type Pt = { x: number; y: number; price: number; logical: number };

const DRAW_KEY = (s: string) => `mint.chart.drawings.${s}`;
const loadDrawings = (s: string): Drawing[] => { try { return JSON.parse(localStorage.getItem(DRAW_KEY(s)) || "[]"); } catch { return []; } };
const saveDrawings = (s: string, d: Drawing[]) => { try { localStorage.setItem(DRAW_KEY(s), JSON.stringify(d)); } catch { /* ignore */ } };

const TOOLS: { key: Tool; icon: string; label: string }[] = [
  { key: "cursor", icon: "plus", label: "Crosshair" },
  { key: "hline", icon: "minus", label: "Horizontal line (click to place)" },
  { key: "trend", icon: "trend", label: "Trend line (click two points)" },
  { key: "measure", icon: "ruler", label: "Measure (or hold Shift and drag)" },
];

export function PriceChart({ symbol, height = 420, levels = [], defaultRange }: { symbol: string; height?: number; levels?: Level[]; defaultRange?: string }) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const series = useRef<{ c?: ISeriesApi<"Candlestick">; v?: ISeriesApi<"Histogram">; s20?: ISeriesApi<"Line">; s50?: ISeriesApi<"Line">; s200?: ISeriesApi<"Line"> }>({});
  const [storedRange, setRange] = useStored("mint.chart.range", "1Y");
  const range = defaultRange && storedRange === "1Y" ? defaultRange : storedRange;
  const [hover, setHover] = useState<Bar | null>(null);
  const [tool, setTool] = useState<Tool>("cursor");
  const [drawings, setDrawings] = useState<Drawing[]>(() => loadDrawings(symbol));
  const [pending, setPending] = useState<{ time: string; price: number } | null>(null);
  const [measure, setMeasure] = useState<{ a: Pt; b: Pt; live: boolean } | null>(null);
  const { data, error } = useFetch((s) => api.bars(symbol, s), [symbol]);
  const toolRef = useRef(tool);
  toolRef.current = tool;
  const pendingRef = useRef(pending);
  pendingRef.current = pending;
  const symbolRef = useRef(symbol);
  symbolRef.current = symbol;

  useEffect(() => { setDrawings(loadDrawings(symbol)); setMeasure(null); setPending(null); }, [symbol]);
  const commit = useCallback((d: Drawing[]) => { setDrawings(d); saveDrawings(symbol, d); }, [symbol]);
  const add = (d: Drawing) => setDrawings((cur) => { const n = [...cur, d]; saveDrawings(symbolRef.current, n); return n; });

  const prevClose = useMemo(() => {
    const m = new Map<string, number>();
    (data?.candles || []).forEach((c: Bar, i: number, arr: Bar[]) => { if (i > 0) m.set(c.time, arr[i - 1].close); });
    return m;
  }, [data]);
  const volByTime = useMemo(() => new Map<string, number>((data?.volume || []).map((v: { time: string; value: number }) => [v.time, v.value])), [data]);

  // ------------------------------------------------------------ chart
  useEffect(() => {
    const c = createChart(box.current!, {
      height, layout: { background: { color: "#ffffff" }, textColor: "rgba(0,0,0,.6)", fontFamily: "Bricolage Grotesque, system-ui", fontSize: 11 },
      grid: { vertLines: { color: "#f2f2f4" }, horzLines: { color: "#f2f2f4" } },
      rightPriceScale: { borderColor: "#e3e3e4" }, timeScale: { borderColor: "#e3e3e4", rightOffset: 4 },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: "rgba(0,0,0,.35)", style: LineStyle.Dashed, labelBackgroundColor: "#202020" },
        horzLine: { color: "rgba(0,0,0,.35)", style: LineStyle.Dashed, labelBackgroundColor: "#202020" },
      },
      autoSize: true,
    });
    chart.current = c;
    series.current.v = c.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol", color: "rgba(0,0,0,.12)", lastValueVisible: false, priceLineVisible: false });
    c.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    series.current.c = c.addCandlestickSeries({ upColor: "#1d9c1e", downColor: "#c90c2c", borderVisible: false, wickUpColor: "#1d9c1e", wickDownColor: "#c90c2c" });
    series.current.s20 = c.addLineSeries({ color: "rgba(255,68,0,.8)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    series.current.s50 = c.addLineSeries({ color: "rgba(0,0,0,.55)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    series.current.s200 = c.addLineSeries({ color: "rgba(11,97,205,.6)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    c.subscribeCrosshairMove((p) => {
      const b = p.seriesData.get(series.current.c!) as Bar | undefined;
      setHover(b && "open" in b ? b : null);
    });
    c.subscribeClick((p: MouseEventParams) => {
      const t = toolRef.current;
      if (!p.point || !series.current.c) return;
      const price = series.current.c.coordinateToPrice(p.point.y);
      if (price == null) return;
      if (t === "hline") {
        add({ kind: "hline", price: +price.toFixed(2) });
        setTool("cursor");
      } else if (t === "trend" && p.time) {
        const pt = { time: String(p.time), price: +price.toFixed(2) };
        const first = pendingRef.current;
        if (!first) setPending(pt);
        else {
          const [a, b] = first.time <= pt.time ? [first, pt] : [pt, first];
          if (a.time !== b.time) add({ kind: "trend", a, b });
          setPending(null);
          setTool("cursor");
        }
      }
    });
    return () => { c.remove(); chart.current = null; };
  }, [height]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!data || !series.current.c) return;
    series.current.c.setData(data.candles);
    series.current.v!.setData(data.volume.map((v: { time: string; value: number }, i: number) => ({ ...v, color: data.candles[i] && data.candles[i].close >= data.candles[i].open ? "rgba(29,156,30,.22)" : "rgba(201,12,44,.2)" })));
    series.current.s20!.setData(data.sma20);
    series.current.s50!.setData(data.sma50);
    series.current.s200!.setData(data.sma200);
  }, [data]);

  // visible range by bar count; re-applied after layout so auto-sizing cannot undo it
  useEffect(() => {
    if (!data || !chart.current || !data.candles.length) return;
    const n = RANGES.find((r) => r[0] === range)?.[1] || 0;
    const apply = () => {
      const ts = chart.current?.timeScale();
      if (!ts) return;
      const len = data.candles.length;
      if (!n || n >= len) ts.fitContent();
      else ts.setVisibleLogicalRange({ from: len - n, to: len - 1 + 4 });
    };
    apply();
    const id = requestAnimationFrame(apply);
    return () => cancelAnimationFrame(id);
  }, [data, range]);

  // plan levels (entry / stop / targets / trigger)
  useEffect(() => {
    const c = series.current.c;
    if (!c || !data) return;
    const lines = levels.filter((l) => Number.isFinite(l.price)).map((l) => c.createPriceLine({
      price: l.price, color: LEVEL_COLOR[l.kind], lineWidth: l.kind === "entry" ? 2 : 1, lineStyle: l.kind === "trigger" ? LineStyle.Dashed : LineStyle.Solid,
      axisLabelVisible: true, title: l.label,
    }));
    return () => lines.forEach((ln) => c.removePriceLine(ln));
  }, [levels, data]);

  // user drawings, saved per stock
  useEffect(() => {
    const c = series.current.c, ch = chart.current;
    if (!c || !ch || !data) return;
    const lines: IPriceLine[] = [];
    const trends: ISeriesApi<"Line">[] = [];
    drawings.forEach((d) => {
      if (d.kind === "hline") lines.push(c.createPriceLine({ price: d.price, color: "#0b61cd", lineWidth: 1, lineStyle: LineStyle.Solid, axisLabelVisible: true, title: "" }));
      else {
        const s = ch.addLineSeries({ color: "#0b61cd", lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
        s.setData([{ time: d.a.time as Time, value: d.a.price }, { time: d.b.time as Time, value: d.b.price }]);
        trends.push(s);
      }
    });
    return () => { lines.forEach((l) => c.removePriceLine(l)); trends.forEach((s) => ch.removeSeries(s)); };
  }, [drawings, data]);

  // ------------------------------------------------------------ measure (tool, or Shift + drag)
  const toPt = (e: React.MouseEvent): Pt | null => {
    const rect = box.current!.getBoundingClientRect();
    const x = e.clientX - rect.left, y = e.clientY - rect.top;
    const price = series.current.c?.coordinateToPrice(y);
    const logical = chart.current?.timeScale().coordinateToLogical(x);
    return price == null || logical == null ? null : { x, y, price, logical };
  };
  const onDown = (e: React.MouseEvent) => {
    if (!(e.shiftKey || tool === "measure") || e.button !== 0) { if (measure && !measure.live) setMeasure(null); return; }
    const p = toPt(e);
    if (!p) return;
    e.preventDefault();
    e.stopPropagation();
    chart.current?.applyOptions({ handleScroll: false, handleScale: false });
    setMeasure({ a: p, b: p, live: true });
  };
  const onMove = (e: React.MouseEvent) => {
    if (!measure?.live) return;
    const p = toPt(e);
    if (p) setMeasure({ ...measure, b: p });
  };
  const endMeasure = () => {
    if (!measure?.live) return;
    chart.current?.applyOptions({ handleScroll: true, handleScale: true });
    setMeasure({ ...measure, live: false });
    if (tool === "measure") setTool("cursor");
  };
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") { setMeasure(null); setPending(null); setTool("cursor"); } };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  const last = useMemo(() => (data?.candles.length ? data.candles[data.candles.length - 1] as Bar : null), [data]);
  const b = hover || last;
  const pc = b ? prevClose.get(b.time) : undefined;
  const chg = b && pc ? b.close - pc : null;
  const chgPct = b && pc ? (b.close / pc - 1) * 100 : null;
  const vol = b ? volByTime.get(b.time) : undefined;

  const m = measure;
  const dPrice = m ? m.b.price - m.a.price : 0;
  const dPct = m && m.a.price ? (dPrice / m.a.price) * 100 : 0;
  const bars = m ? Math.round(m.b.logical - m.a.logical) : 0;

  return (
    <div>
      <div className="row between" style={{ marginBottom: 10, flexWrap: "wrap", gap: 10 }}>
        <div className="row label" style={{ gap: 12, flexWrap: "wrap" }}>
          {b && <>
            <span className="muted">{b.time}</span>
            <span>O <b className="num">{num(b.open)}</b></span><span>H <b className="num">{num(b.high)}</b></span>
            <span>L <b className="num">{num(b.low)}</b></span><span>C <b className="num">{num(b.close)}</b></span>
            {chg != null && <b className={`num ${cls(chg)}`}>{chg > 0 ? "+" : ""}{num(chg)} ({pct(chgPct)})</b>}
            {vol != null && <span className="muted">Vol <b className="num" style={{ color: "var(--ink)" }}>{fmtVol(vol)}</b></span>}
          </>}
          <span className="row" style={{ gap: 10 }}>
            <span className="row" style={{ gap: 4 }}><i style={{ width: 10, height: 2, background: "rgba(255,68,0,.8)" }} />20</span>
            <span className="row" style={{ gap: 4 }}><i style={{ width: 10, height: 2, background: "rgba(0,0,0,.55)" }} />50</span>
            <span className="row" style={{ gap: 4 }}><i style={{ width: 10, height: 2, background: "rgba(11,97,205,.6)" }} />200</span>
          </span>
          {data && !data.adjusted && <span className="badge" title="Exchange prices without split/bonus adjustment">Unadjusted</span>}
        </div>
        <div className="row" style={{ gap: 8 }}>
          <div className="seg" role="toolbar" aria-label="Drawing tools">
            {TOOLS.map((t) => (
              <button key={t.key} className={tool === t.key ? "on" : ""} title={t.label} aria-label={t.label} onClick={() => { setTool(t.key); setPending(null); }} style={{ padding: "0 9px" }}>
                <Icon name={t.icon} size={14} />
              </button>
            ))}
          </div>
          {drawings.length > 0 && <div className="seg">
            <button title="Undo last drawing" onClick={() => commit(drawings.slice(0, -1))}>Undo</button>
            <button title="Remove all drawings on this stock" onClick={() => commit([])}>Clear</button>
          </div>}
          <div className="seg">{RANGES.map(([r]) => <button key={r} className={range === r ? "on" : ""} onClick={() => setRange(r)}>{r}</button>)}</div>
        </div>
      </div>
      <div ref={box} style={{ height, position: "relative", cursor: tool === "cursor" ? "crosshair" : "copy" }}
        onMouseDownCapture={onDown} onMouseMove={onMove} onMouseUp={endMeasure} onMouseLeave={endMeasure}>
        {error && <div className="empty" style={{ position: "absolute", inset: 0, zIndex: 3, background: "#fff" }}>No price history available.</div>}
        {(tool !== "cursor" || pending) && (
          <div className="label" style={{ position: "absolute", left: 10, top: 8, zIndex: 4, background: "var(--ink)", color: "var(--paper)", borderRadius: "var(--r-pill)", padding: "4px 12px", pointerEvents: "none" }}>
            {tool === "hline" ? "Click to place a horizontal line" : tool === "trend" ? (pending ? "Click the second point" : "Click the first point") : "Drag to measure"} · Esc to cancel
          </div>
        )}
        {m && (
          <>
            <div style={{ position: "absolute", zIndex: 4, pointerEvents: "none", left: Math.min(m.a.x, m.b.x), top: Math.min(m.a.y, m.b.y),
              width: Math.abs(m.b.x - m.a.x), height: Math.abs(m.b.y - m.a.y),
              background: dPrice >= 0 ? "rgb(29 156 30 / .12)" : "rgb(201 12 44 / .12)", border: `1px solid ${dPrice >= 0 ? "var(--up)" : "var(--down)"}` }} />
            <div className="num" style={{ position: "absolute", zIndex: 5, pointerEvents: "none", left: Math.min(m.b.x + 10, (box.current?.clientWidth || 600) - 200), top: Math.max(4, m.b.y + (dPrice >= 0 ? -54 : 10)),
              background: dPrice >= 0 ? "var(--up)" : "var(--down)", color: "#fff", borderRadius: 10, padding: "6px 10px", fontSize: 12, lineHeight: 1.35, whiteSpace: "nowrap" }}>
              <b>{dPrice >= 0 ? "+" : ""}{num(dPrice)} ({dPct >= 0 ? "+" : ""}{dPct.toFixed(2)}%)</b><br />
              {Math.abs(bars)} bar{Math.abs(bars) === 1 ? "" : "s"} · {num(m.a.price)} → {num(m.b.price)}
            </div>
          </>
        )}
      </div>
      <div className="micro faint" style={{ marginTop: 6 }}>Hold Shift and drag to measure · scroll to zoom · drag to pan</div>
    </div>
  );
}

function fmtVol(v: number) {
  if (v >= 1e7) return `${(v / 1e7).toFixed(2)} cr`;
  if (v >= 1e5) return `${(v / 1e5).toFixed(2)} L`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)} K`;
  return String(Math.round(v));
}
