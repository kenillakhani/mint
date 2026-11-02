import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { DataGrid, sortRows, type Sort } from "../components/DataGrid";
import { Icon } from "../components/Icon";
import { ErrorBox, Loading } from "../components/bits";
import type { Row } from "../lib/api";
import { DEFAULT_COLS, FIELD_BY_KEY, FIELDS, QUERY_FIELDS, type Field } from "../lib/columns";
import { isNum } from "../lib/format";
import { useStored, useWatchlist } from "../lib/hooks";
import { compile } from "../lib/query";
import { useUniverse } from "../lib/universe";

const PRESETS: { label: string; q: string }[] = [
  { label: "All", q: "" },
  { label: "Momentum leaders", q: "mompct >= 90" },
  { label: "Fast growers", q: "growthpct >= 80 and salesgrowth > 15" },
  { label: "Momentum + growth", q: "mompct >= 70 and growthpct >= 70" },
  { label: "Near 52W high", q: "fromhigh > -5" },
  { label: "Big movers today", q: "chg > 4 or chg < -4" },
  { label: "Volume spike", q: "volratio >= 2" },
  { label: "Live setups", q: "signal = breakout or signal ~ pullback" },
  { label: "Setting up", q: "signal ~ coiling or signal ~ resting" },
  { label: "Quality at a discount", q: "roe > 18 and de < 0.5 and fromhigh < -20" },
  { label: "Value", q: "pe > 0 and pe < 15 and roe > 12" },
  { label: "Debt-free compounders", q: "de < 0.1 and roce > 20" },
  { label: "Oversold", q: "rsi < 30" },
];

const SCOPES = [
  { key: "n500", label: "NIFTY 500", test: (r: Row) => r.tags.includes("N500") },
  { key: "all", label: "All NSE", test: () => true },
  { key: "n100", label: "NIFTY 100", test: (r: Row) => r.tags.includes("N100") },
  { key: "n50", label: "NIFTY 50", test: (r: Row) => r.tags.includes("N50") },
];
const MONEY = new Set(["mcap", "adv", "turnover"]);

type Range = { key: string; min: string; max: string };

/** Money fields are expressed in crore inside queries and range filters. */
const queryRecord = (r: Row) => ({ ...r, mcap: isNum(r.mcap) ? r.mcap / 1e7 : null, adv: isNum(r.adv) ? r.adv / 1e7 : null,
  turnover: isNum(r.turnover) ? r.turnover / 1e7 : null, tags: r.tags, signal: r.signal?.title ?? null } as Record<string, unknown>);

export function Screener() {
  const nav = useNavigate();
  const { rows, loading, error, reload } = useUniverse();
  const wl = useWatchlist();
  const [params, setParams] = useSearchParams();
  const [cols, setCols] = useStored<string[]>("mint.screener.cols.v2", DEFAULT_COLS);
  const [sort, setSort] = useStored<Sort>("mint.screener.sort", [{ key: "mcap", dir: -1 }]);
  const [scope, setScope] = useStored("mint.screener.scope", "n500");
  const [ranges, setRanges] = useStored<Range[]>("mint.screener.ranges", []);
  const [query, setQuery] = useState(params.get("q") ?? "");
  const [industries, setIndustries] = useState<string[]>(params.get("industry") ? [params.get("industry")!] : []);
  const [trend, setTrend] = useState<string[]>([]);
  const [onlyWl, setOnlyWl] = useState(params.get("watch") === "1");
  const [indSearch, setIndSearch] = useState("");
  const [showCols, setShowCols] = useState(false);

  useEffect(() => { // keep the URL shareable
    const p = new URLSearchParams();
    if (query) p.set("q", query);
    if (industries.length === 1) p.set("industry", industries[0]);
    setParams(p, { replace: true });
  }, [query, industries, setParams]);

  const compiled = useMemo(() => {
    try { return { pred: compile(query, QUERY_FIELDS), err: null as string | null }; }
    catch (e) { return { pred: null, err: (e as Error).message }; }
  }, [query]);

  const scoped = useMemo(() => {
    const s = SCOPES.find((x) => x.key === scope) || SCOPES[0];
    return rows.filter(s.test);
  }, [rows, scope]);

  const filtered = useMemo(() => {
    const ind = new Set(industries);
    const rs = ranges.filter((r) => r.min !== "" || r.max !== "").map((r) => ({ ...r, lo: r.min === "" ? -Infinity : +r.min, hi: r.max === "" ? Infinity : +r.max }));
    return scoped.filter((r) => {
      if (ind.size && !ind.has(r.industry || "")) return false;
      if (trend.length && !trend.includes(r.trend || "")) return false;
      if (onlyWl && !wl.includes(r.symbol)) return false;
      if (rs.length || compiled.pred) {
        const rec = queryRecord(r);
        for (const x of rs) {
          const v = rec[x.key];
          if (typeof v !== "number" || !Number.isFinite(v) || v < x.lo || v > x.hi) return false;
        }
        if (compiled.pred && !compiled.pred(rec)) return false;
      }
      return true;
    });
  }, [scoped, industries, trend, onlyWl, wl, ranges, compiled.pred]);

  const indCounts = useMemo(() => {
    const m = new Map<string, number>();
    scoped.forEach((r) => r.industry && m.set(r.industry, (m.get(r.industry) || 0) + 1));
    return [...m.entries()].sort((a, b) => b[1] - a[1]);
  }, [scoped]);

  const colDefs = useMemo(() => cols.map((k) => FIELD_BY_KEY.get(k)).filter(Boolean) as Field[], [cols]);
  const stats = useMemo(() => {
    const ch = filtered.map((r) => r.chg).filter(isNum);
    return { up: ch.filter((c) => c > 0).length, down: ch.filter((c) => c < 0).length, avg: ch.length ? ch.reduce((a, b) => a + b, 0) / ch.length : null };
  }, [filtered]);

  const exportCsv = () => {
    const out = sortRows(filtered, colDefs, sort);
    const fs = colDefs.filter((c) => c.key !== "star" && c.key !== "range52");
    const esc = (v: unknown) => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const csv = [fs.map((c) => c.label).join(","), ...out.map((r) => fs.map((c) => esc(c.get(r))).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = `mint-screen-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
  };

  const active: { label: string; clear: () => void }[] = [
    ...industries.map((i) => ({ label: i, clear: () => setIndustries(industries.filter((x) => x !== i)) })),
    ...trend.map((t) => ({ label: t, clear: () => setTrend(trend.filter((x) => x !== t)) })),
    ...ranges.filter((r) => r.min !== "" || r.max !== "").map((r) => ({
      label: `${FIELD_BY_KEY.get(r.key)?.label} ${r.min !== "" ? `≥ ${r.min}` : ""}${r.min !== "" && r.max !== "" ? " · " : ""}${r.max !== "" ? `≤ ${r.max}` : ""}`,
      clear: () => setRanges(ranges.filter((x) => x.key !== r.key)),
    })),
    ...(onlyWl ? [{ label: "Watchlist", clear: () => setOnlyWl(false) }] : []),
  ];

  return (
    <main className="page">
      <div className="page-head">
        <div>
          <h1>Screener</h1>
          <p>{filtered.length.toLocaleString("en-IN")} of {scoped.length.toLocaleString("en-IN")} stocks
            {stats.avg != null && <> · <span className="up">{stats.up} up</span> · <span className="dn">{stats.down} down</span></>}</p>
        </div>
        <div className="row">
          <div className="seg">{SCOPES.map((s) => <button key={s.key} className={scope === s.key ? "on" : ""} onClick={() => setScope(s.key)}>{s.label}</button>)}</div>
          <div style={{ position: "relative" }}>
            <button className="btn outline sm" onClick={() => setShowCols((v) => !v)}><Icon name="columns" size={16} /> Columns</button>
            {showCols && <ColumnPicker cols={cols} setCols={setCols} onClose={() => setShowCols(false)} />}
          </div>
          <button className="btn sm" onClick={exportCsv}><Icon name="download" size={16} /> Export</button>
        </div>
      </div>

      <div className="stack" style={{ marginBottom: 14 }}>
        <div className="input-wrap">
          <Icon name="filter" size={16} />
          <input className="input" style={{ height: 50, fontSize: 15, borderColor: compiled.err ? "var(--down)" : undefined }}
            placeholder="Query: pe < 25 and roe > 15 and mcap > 20000cr and industry ~ bank" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        <div className="row between">
          <div className="chip-scroll">
            {PRESETS.map((p) => <button key={p.label} className={`chip white${query === p.q ? " on" : ""}`} onClick={() => setQuery(p.q)}>{p.label}</button>)}
          </div>
        </div>
        {compiled.err && query && <div className="label dn">{compiled.err}. Fields: {Object.keys(QUERY_FIELDS).filter((k) => !k.includes("_")).slice(0, 40).join(", ")}</div>}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "250px minmax(0, 1fr)", gap: 20, alignItems: "start" }} className="screener-body">
        <aside className="card stack" style={{ position: "sticky", top: 84, maxHeight: "calc(100vh - 104px)", overflow: "auto", gap: 18 }}>
          <div className="stack" style={{ gap: 8 }}>
            <div className="caps">Watchlist</div>
            <button className={`chip${onlyWl ? " on" : ""}`} onClick={() => setOnlyWl(!onlyWl)}>Only my watchlist <span className="count">{wl.length}</span></button>
          </div>
          <div className="stack" style={{ gap: 8 }}>
            <div className="caps">Trend</div>
            <div className="chip-row">{["uptrend", "sideways", "downtrend"].map((t) => (
              <button key={t} className={`chip${trend.includes(t) ? " on" : ""}`} onClick={() => setTrend(trend.includes(t) ? trend.filter((x) => x !== t) : [...trend, t])}>{t}</button>
            ))}</div>
          </div>
          <RangeFilters ranges={ranges} setRanges={setRanges} />
          <div className="stack" style={{ gap: 8 }}>
            <div className="row between"><span className="caps">Industry</span>{industries.length > 0 && <button className="dot-link" onClick={() => setIndustries([])}><span>Clear</span></button>}</div>
            <input className="input sm" placeholder="Find industry" value={indSearch} onChange={(e) => setIndSearch(e.target.value)} />
            <div className="stack" style={{ gap: 2 }}>
              {indCounts.filter(([i]) => i.toLowerCase().includes(indSearch.toLowerCase())).map(([i, c]) => (
                <label key={i} className="row label" style={{ cursor: "pointer", padding: "4px 2px" }}>
                  <input type="checkbox" checked={industries.includes(i)} onChange={() => setIndustries(industries.includes(i) ? industries.filter((x) => x !== i) : [...industries, i])} />
                  <span className="grow ellipsis">{i}</span><span className="faint">{c}</span>
                </label>
              ))}
            </div>
          </div>
        </aside>

        <section className="card flush">
          {active.length > 0 && (
            <div className="row wrap" style={{ padding: "12px 14px", gap: 6 }}>
              {active.map((a) => <span key={a.label} className="active-chip"><span>{a.label}</span><button onClick={a.clear} aria-label="Remove">×</button></span>)}
              <button className="dot-link" style={{ marginLeft: 8 }} onClick={() => { setIndustries([]); setTrend([]); setRanges([]); setOnlyWl(false); setQuery(""); }}><span>Clear all</span></button>
            </div>
          )}
          {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !rows.length ? <div style={{ padding: 20 }}><Loading h={480} /></div> : (
            <DataGrid rows={filtered} cols={colDefs} sort={sort} onSort={setSort} rowKey={(r) => r.symbol} height="calc(100vh - 290px)"
              onRow={(r, e) => (e.metaKey || e.ctrlKey ? window.open(`/c/${r.symbol}`, "_blank") : nav(`/c/${r.symbol}`))}
              empty={<div className="empty"><h3>No stocks match</h3><p className="label">Loosen a filter or clear the query.</p></div>} />
          )}
        </section>
      </div>
      <style>{`@media (max-width: 900px) { .screener-body { grid-template-columns: 1fr !important; } .screener-body > aside { position: static !important; max-height: none !important; } }`}</style>
    </main>
  );
}

function RangeFilters({ ranges, setRanges }: { ranges: Range[]; setRanges: (r: Range[]) => void }) {
  const numeric = FIELDS.filter((f) => f.range && !ranges.some((r) => r.key === f.key));
  const update = (key: string, p: Partial<Range>) => setRanges(ranges.map((r) => (r.key === key ? { ...r, ...p } : r)));
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="caps">Ranges</div>
      {ranges.map((r) => {
        const f = FIELD_BY_KEY.get(r.key)!;
        return (
          <div key={r.key} className="stack" style={{ gap: 4 }}>
            <div className="row between label"><span>{f.label}{MONEY.has(r.key) ? " (₹ cr)" : f.unit === "%" ? " (%)" : ""}</span>
              <button className="icon-btn sm" style={{ width: 22, height: 22 }} onClick={() => setRanges(ranges.filter((x) => x.key !== r.key))}><Icon name="close" size={12} /></button></div>
            <div className="row" style={{ gap: 6 }}>
              <input className="input sm" style={{ width: "50%" }} placeholder="min" inputMode="decimal" value={r.min} onChange={(e) => update(r.key, { min: e.target.value })} />
              <input className="input sm" style={{ width: "50%" }} placeholder="max" inputMode="decimal" value={r.max} onChange={(e) => update(r.key, { max: e.target.value })} />
            </div>
          </div>
        );
      })}
      <select className="input sm" value="" onChange={(e) => e.target.value && setRanges([...ranges, { key: e.target.value, min: "", max: "" }])}>
        <option value="">+ Add range filter</option>
        {[...new Set(numeric.map((f) => f.group))].map((g) => (
          <optgroup key={g} label={g}>{numeric.filter((f) => f.group === g).map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}</optgroup>
        ))}
      </select>
    </div>
  );
}

function ColumnPicker({ cols, setCols, onClose }: { cols: string[]; setCols: (c: string[]) => void; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) onClose(); };
    setTimeout(() => document.addEventListener("mousedown", h));
    return () => document.removeEventListener("mousedown", h);
  }, [onClose]);
  const groups = [...new Set(FIELDS.filter((f) => f.group).map((f) => f.group))];
  return (
    <div className="popover" ref={ref} style={{ right: 0, top: 44, width: 520, maxHeight: 520, overflow: "auto" }}>
      <div className="row between" style={{ marginBottom: 10 }}>
        <span className="caps">Columns</span>
        <button className="dot-link" onClick={() => setCols(DEFAULT_COLS)}><span>Reset</span></button>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 14 }}>
        {groups.map((g) => (
          <div key={g} className="stack" style={{ gap: 4 }}>
            <div className="label sym">{g}</div>
            {FIELDS.filter((f) => f.group === g).map((f) => (
              <label key={f.key} className="row label" style={{ gap: 6, cursor: "pointer" }} title={f.desc}>
                <input type="checkbox" checked={cols.includes(f.key)} disabled={f.key === "symbol"}
                  onChange={() => setCols(cols.includes(f.key) ? cols.filter((c) => c !== f.key) : FIELDS.map((x) => x.key).filter((k) => k === f.key || cols.includes(k)))} />
                {f.label}
              </label>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}
