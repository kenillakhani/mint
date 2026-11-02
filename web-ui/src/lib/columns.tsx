import type { Col } from "../components/DataGrid";
import { Star } from "../components/bits";
import type { Row } from "./api";
import { cls, cr, heat, isNum, num, pct, titleCase } from "./format";

/** Every screener field: grid column + query-language name + filter range metadata. */
export type Field = Col<Row> & { q: string; group: string; unit?: string; range?: boolean; desc?: string };

const n = (v: number | null, d = 1) => (isNum(v) ? <span className="num">{num(v, d)}</span> : <span className="faint">–</span>);
const p = (v: number | null, d = 1) => (isNum(v) ? <span className={`num ${cls(v)}`}>{pct(v, d)}</span> : <span className="faint">–</span>);
const ph = (v: number | null, d = 2, scale = 5) => (isNum(v)
  ? <span className={`num heat ${cls(v)}`} style={{ background: heat(v, scale) }}>{pct(v, d)}</span> : <span className="faint">–</span>);
const plain = (v: number | null, d = 1, suffix = "%") => (isNum(v) ? <span className="num">{num(v, d)}{suffix}</span> : <span className="faint">–</span>);

export const FIELDS: Field[] = [
  { key: "star", label: "", q: "", group: "", get: () => null, render: (r) => <Star symbol={r.symbol} />, width: 36, className: "c" },
  { key: "symbol", label: "Symbol", q: "symbol", group: "Identity", get: (r) => r.symbol, sticky: true, width: 110,
    render: (r) => <span className="sym">{r.symbol}</span> },
  { key: "name", label: "Company", q: "name", group: "Identity", get: (r) => r.name, className: "name", width: 180 },
  { key: "industry", label: "Industry", q: "industry", group: "Identity", get: (r) => r.industry, className: "name", width: 150,
    render: (r) => (r.industry ? <span className="muted">{r.industry}</span> : <span className="faint">–</span>) },
  { key: "tags", label: "Tags", q: "tag", group: "Identity", get: (r) => r.tags.join(" "), width: 90,
    render: (r) => <span className="row" style={{ gap: 4 }}>{r.tags.filter((t) => t !== "N500").map((t) => <span key={t} className="badge">{t}</span>)}</span> },

  { key: "ltp", label: "LTP", q: "ltp", group: "Price", get: (r) => r.ltp, align: "r", render: (r) => n(r.ltp, 2), range: true, unit: "₹" },
  { key: "chg", label: "1D", q: "chg", group: "Price", get: (r) => r.chg, align: "r", render: (r) => ph(r.chg, 2, 5), range: true, unit: "%", desc: "Change today" },
  { key: "r1w", label: "1W", q: "r1w", group: "Price", get: (r) => r.r1w, align: "r", render: (r) => p(r.r1w), range: true, unit: "%" },
  { key: "r1m", label: "1M", q: "r1m", group: "Price", get: (r) => r.r1m, align: "r", render: (r) => p(r.r1m), range: true, unit: "%" },
  { key: "r3m", label: "3M", q: "r3m", group: "Price", get: (r) => r.r3m, align: "r", render: (r) => p(r.r3m), range: true, unit: "%" },
  { key: "r6m", label: "6M", q: "r6m", group: "Price", get: (r) => r.r6m, align: "r", render: (r) => p(r.r6m), range: true, unit: "%" },
  { key: "r1y", label: "1Y", q: "r1y", group: "Price", get: (r) => r.r1y, align: "r", render: (r) => p(r.r1y), range: true, unit: "%" },
  { key: "from_high", label: "From 52W hi", q: "fromhigh", group: "Price", get: (r) => r.from_high, align: "r", render: (r) => p(r.from_high), range: true, unit: "%" },
  { key: "range52", label: "52W range", q: "", group: "Price", get: (r) => (isNum(r.ltp) && isNum(r.low52) && isNum(r.high52) && r.high52 > r.low52 ? (r.ltp - r.low52) / (r.high52 - r.low52) : null),
    render: (r) => {
      if (!isNum(r.ltp) || !isNum(r.low52) || !isNum(r.high52) || r.high52 <= r.low52) return <span className="faint">–</span>;
      const x = Math.max(0, Math.min(1, (r.ltp - r.low52) / (r.high52 - r.low52)));
      return <div className="range" title={`${num(r.low52)} – ${num(r.high52)}`}><i style={{ left: `calc(${x * 100}% - 1px)` }} /></div>;
    }, width: 90 },

  { key: "mcap", label: "M Cap", q: "mcap", group: "Size", get: (r) => r.mcap, align: "r", render: (r) => <span className="num">{cr(r.mcap)}</span>, range: true, unit: "₹ cr", desc: "Market cap in crore" },
  { key: "turnover", label: "Turnover", q: "turnover", group: "Size", get: (r) => r.turnover, align: "r", render: (r) => <span className="num">{cr(r.turnover)}</span>, range: true, unit: "₹ cr", desc: "Traded value, last session" },
  { key: "adv", label: "ADV 20D", q: "adv", group: "Size", get: (r) => r.adv, align: "r", render: (r) => <span className="num">{cr(r.adv)}</span>, range: true, unit: "₹ cr", desc: "Average daily traded value" },

  { key: "pe", label: "P/E", q: "pe", group: "Valuation", get: (r) => r.pe, align: "r", render: (r) => n(r.pe), range: true },
  { key: "pb", label: "P/B", q: "pb", group: "Valuation", get: (r) => r.pb, align: "r", render: (r) => n(r.pb), range: true },
  { key: "ps", label: "P/S", q: "ps", group: "Valuation", get: (r) => r.ps, align: "r", render: (r) => n(r.ps), range: true },
  { key: "ev_ebitda", label: "EV/EBITDA", q: "evebitda", group: "Valuation", get: (r) => r.ev_ebitda, align: "r", render: (r) => n(r.ev_ebitda), range: true },
  { key: "fcf_yield", label: "FCF yld", q: "fcfyield", group: "Valuation", get: (r) => r.fcf_yield, align: "r", render: (r) => plain(r.fcf_yield), range: true, unit: "%" },

  { key: "roe", label: "ROE", q: "roe", group: "Quality", get: (r) => r.roe, align: "r", render: (r) => plain(r.roe), range: true, unit: "%" },
  { key: "roce", label: "ROCE", q: "roce", group: "Quality", get: (r) => r.roce, align: "r", render: (r) => plain(r.roce), range: true, unit: "%" },
  { key: "op_margin", label: "OPM", q: "opm", group: "Quality", get: (r) => r.op_margin, align: "r", render: (r) => plain(r.op_margin), range: true, unit: "%" },
  { key: "net_margin", label: "NPM", q: "npm", group: "Quality", get: (r) => r.net_margin, align: "r", render: (r) => plain(r.net_margin), range: true, unit: "%" },
  { key: "de", label: "D/E", q: "de", group: "Quality", get: (r) => r.de, align: "r", render: (r) => n(r.de, 2), range: true },

  { key: "rev_yoy", label: "Sales YoY", q: "salesgrowth", group: "Growth", get: (r) => r.rev_yoy, align: "r", render: (r) => p(r.rev_yoy), range: true, unit: "%", desc: "Latest quarter vs same quarter last year" },
  { key: "ni_yoy", label: "Profit YoY", q: "profitgrowth", group: "Growth", get: (r) => r.ni_yoy, align: "r", render: (r) => p(r.ni_yoy), range: true, unit: "%" },
  { key: "margin_chg", label: "OPM Δ bps", q: "marginchange", group: "Growth", get: (r) => r.margin_chg, align: "r", render: (r) => (isNum(r.margin_chg) ? <span className={`num ${cls(r.margin_chg)}`}>{r.margin_chg > 0 ? "+" : ""}{Math.round(r.margin_chg)}</span> : <span className="faint">–</span>), range: true },

  { key: "rsi", label: "RSI", q: "rsi", group: "Technicals", get: (r) => r.rsi, align: "r", render: (r) => (isNum(r.rsi) ? <span className={`num ${r.rsi >= 70 ? "dn" : r.rsi <= 30 ? "up" : ""}`}>{r.rsi.toFixed(0)}</span> : <span className="faint">–</span>), range: true },
  { key: "trend", label: "Trend", q: "trend", group: "Technicals", get: (r) => r.trend,
    render: (r) => (r.trend ? <span className={`badge ${r.trend === "uptrend" ? "up" : r.trend === "downtrend" ? "dn" : ""}`}>{titleCase(r.trend)}</span> : <span className="faint">–</span>) },
  { key: "vol_ratio", label: "Vol ×", q: "volratio", group: "Technicals", get: (r) => r.vol_ratio, align: "r", render: (r) => (isNum(r.vol_ratio) ? <span className={`num${r.vol_ratio >= 2 ? " sym" : ""}`}>{r.vol_ratio.toFixed(1)}×</span> : <span className="faint">–</span>), range: true, desc: "Volume vs 20-day average" },
  { key: "atr_pct", label: "ATR %", q: "atr", group: "Technicals", get: (r) => r.atr_pct, align: "r", render: (r) => plain(r.atr_pct), range: true, unit: "%" },
  { key: "mom", label: "Mom 6-1", q: "mom", group: "Signals", get: (r) => r.mom, align: "r", render: (r) => p(r.mom), range: true, unit: "%", desc: "126-day return skipping the last 21 days (the tested momentum form)" },
  { key: "mom_pct", label: "Mom pctl", q: "mompct", group: "Signals", get: (r) => r.mom_pct, align: "r", render: (r) => bar(r.mom_pct), range: true, desc: "Momentum percentile in the universe (100 = strongest)" },
  { key: "rev_pct", label: "Growth pctl", q: "growthpct", group: "Signals", get: (r) => r.rev_pct, align: "r", render: (r) => bar(r.rev_pct), range: true, desc: "Revenue growth percentile (100 = fastest)" },
  { key: "score", label: "Score", q: "score", group: "Signals", get: (r) => r.score, align: "r", render: (r) => n(r.score, 0), range: true },
  { key: "setup", label: "Setup", q: "setup", group: "Signals", get: (r) => r.setup,
    render: (r) => (r.setup === "qualifying" ? <span className="badge ink">Qualifying</span> : r.setup === "below_threshold" ? <span className="badge">Forming</span> : <span className="faint">–</span>) },
  { key: "signal", label: "Signal", q: "signal", group: "Signals", get: (r) => r.signal?.title ?? null, width: 150,
    desc: "The strongest current idea for this stock (setups, setting up, catalysts, live triggers, tested screens)",
    render: (r) => (r.signal ? <span className={`badge ${r.signal.kind === "setup" ? "ink" : r.signal.direction === "long" ? "up" : r.signal.direction === "short" ? "dn" : ""}`}>{r.signal.title}</span> : <span className="faint">–</span>) },
  { key: "links", label: "Links", q: "links", group: "Ecosystem", get: (r) => r.links, align: "r", render: (r) => (r.links ? <span className="num">{r.links}</span> : <span className="faint">–</span>), range: true, desc: "Mapped ecosystem connections" },
];

function bar(v: number | null) {
  if (!isNum(v)) return <span className="faint">–</span>;
  return <span className="bar-cell"><span className="num">{v.toFixed(0)}</span><i style={{ width: Math.max(2, v * 0.4) }} /></span>;
}

export const FIELD_BY_KEY = new Map(FIELDS.map((f) => [f.key, f]));
export const QUERY_FIELDS: Record<string, string> = Object.fromEntries(
  FIELDS.filter((f) => f.q).flatMap((f) => [[f.q, f.key], [f.key.toLowerCase(), f.key]]).concat([["sector", "industry"], ["price", "ltp"], ["change", "chg"]]),
);

export const DEFAULT_COLS = ["star", "symbol", "name", "ltp", "chg", "r1w", "r1m", "r3m", "range52", "mcap", "pe", "roe", "rev_yoy", "rsi", "signal", "mom_pct"];
