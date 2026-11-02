import { createChart, CrosshairMode, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import { num } from "../lib/format";
import { useFetch, useStored } from "../lib/hooks";

const RANGES: [string, number][] = [["1M", 22], ["3M", 66], ["6M", 130], ["1Y", 252], ["3Y", 756], ["5Y", 1260], ["Max", 0]];
type Bar = { time: string; open: number; high: number; low: number; close: number };

export type Level = { price: number; label: string; kind: "entry" | "stop" | "target" | "trigger" };
const LEVEL_COLOR: Record<Level["kind"], string> = { entry: "#000000", stop: "#c90c2c", target: "#1d9c1e", trigger: "#ff4400" };

export function PriceChart({ symbol, height = 420, levels = [], defaultRange }: { symbol: string; height?: number; levels?: Level[]; defaultRange?: string }) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const series = useRef<{ c?: ISeriesApi<"Candlestick">; v?: ISeriesApi<"Histogram">; s20?: ISeriesApi<"Line">; s50?: ISeriesApi<"Line">; s200?: ISeriesApi<"Line"> }>({});
  const [storedRange, setRange] = useStored("mint.chart.range", "1Y");
  const range = defaultRange && storedRange === "1Y" ? defaultRange : storedRange;
  const [hover, setHover] = useState<Bar | null>(null);
  const { data, error } = useFetch((s) => api.bars(symbol, s), [symbol]);

  useEffect(() => {
    const c = createChart(box.current!, {
      height, layout: { background: { color: "#ffffff" }, textColor: "rgba(0,0,0,.6)", fontFamily: "Bricolage Grotesque, system-ui", fontSize: 11 },
      grid: { vertLines: { color: "#f2f2f4" }, horzLines: { color: "#f2f2f4" } },
      rightPriceScale: { borderColor: "#e3e3e4" }, timeScale: { borderColor: "#e3e3e4" }, crosshair: { mode: CrosshairMode.Normal },
      autoSize: true,
    });
    chart.current = c;
    series.current.v = c.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol", color: "rgba(0,0,0,.12)" });
    c.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    series.current.c = c.addCandlestickSeries({ upColor: "#1d9c1e", downColor: "#c90c2c", borderVisible: false, wickUpColor: "#1d9c1e", wickDownColor: "#c90c2c" });
    series.current.s20 = c.addLineSeries({ color: "rgba(255,68,0,.8)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    series.current.s50 = c.addLineSeries({ color: "rgba(0,0,0,.55)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    series.current.s200 = c.addLineSeries({ color: "rgba(11,97,205,.6)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    c.subscribeCrosshairMove((p) => {
      const b = p.seriesData.get(series.current.c!) as Bar | undefined;
      setHover(b && "open" in b ? b : null);
    });
    return () => { c.remove(); chart.current = null; };
  }, [height]);

  useEffect(() => {
    if (!data || !series.current.c) return;
    series.current.c.setData(data.candles);
    series.current.v!.setData(data.volume.map((v: any, i: number) => ({ ...v, color: data.candles[i] && data.candles[i].close >= data.candles[i].open ? "rgba(29,156,30,.22)" : "rgba(201,12,44,.2)" })));
    series.current.s20!.setData(data.sma20);
    series.current.s50!.setData(data.sma50);
    series.current.s200!.setData(data.sma200);
  }, [data]);

  useEffect(() => {
    const c = series.current.c;
    if (!c || !data) return;
    const lines = levels.filter((l) => Number.isFinite(l.price)).map((l) => c.createPriceLine({
      price: l.price, color: LEVEL_COLOR[l.kind], lineWidth: l.kind === "entry" ? 2 : 1, lineStyle: l.kind === "trigger" ? 2 : 0,
      axisLabelVisible: true, title: l.label,
    }));
    return () => lines.forEach((ln) => c.removePriceLine(ln));
  }, [levels, data]);

  useEffect(() => {
    if (!data || !chart.current || !data.candles.length) return;
    const n = RANGES.find((r) => r[0] === range)?.[1] || 0;
    const ts = chart.current.timeScale();
    if (!n || n >= data.candles.length) ts.fitContent();
    else ts.setVisibleRange({ from: data.candles[data.candles.length - n].time as unknown as UTCTimestamp, to: data.candles[data.candles.length - 1].time as unknown as UTCTimestamp });
  }, [data, range]);

  const last = useMemo(() => (data?.candles.length ? data.candles[data.candles.length - 1] as Bar : null), [data]);
  const b = hover || last;

  return (
    <div>
      <div className="row between" style={{ marginBottom: 10, flexWrap: "wrap" }}>
        <div className="row label" style={{ gap: 14 }}>
          {b && <>
            <span className="muted">{b.time}</span>
            <span>O <b className="num">{num(b.open)}</b></span><span>H <b className="num">{num(b.high)}</b></span>
            <span>L <b className="num">{num(b.low)}</b></span><span>C <b className="num">{num(b.close)}</b></span>
          </>}
          <span className="row" style={{ gap: 10 }}>
            <span className="row" style={{ gap: 4 }}><i style={{ width: 10, height: 2, background: "rgba(255,68,0,.8)" }} />20</span>
            <span className="row" style={{ gap: 4 }}><i style={{ width: 10, height: 2, background: "rgba(0,0,0,.55)" }} />50</span>
            <span className="row" style={{ gap: 4 }}><i style={{ width: 10, height: 2, background: "rgba(11,97,205,.6)" }} />200</span>
          </span>
          {data && !data.adjusted && <span className="badge" title="Exchange prices without split/bonus adjustment">Unadjusted</span>}
        </div>
        <div className="seg">{RANGES.map(([r]) => <button key={r} className={range === r ? "on" : ""} onClick={() => setRange(r)}>{r}</button>)}</div>
      </div>
      <div ref={box} style={{ height, position: "relative" }}>
        {error && <div className="empty" style={{ position: "absolute", inset: 0, zIndex: 3, background: "#fff" }}>No price history available.</div>}
      </div>
    </div>
  );
}
