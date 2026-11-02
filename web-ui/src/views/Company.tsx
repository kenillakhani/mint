import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { DataGrid, type Sort } from "../components/DataGrid";
import { EcosystemGraph, foldUnits, sides, SIDE_LABEL, type Selection } from "../components/EcosystemGraph";
import { Icon } from "../components/Icon";
import { NewsFeed, NewsSheet } from "../components/News";
import { PriceChart, type Level } from "../components/PriceChart";
import { ErrorBox, Loading, Notes, Sheet, Star } from "../components/bits";
import { api, type Company as C, type GEdge, type Graph, type Idea, type NewsItem } from "../lib/api";
import { FIELD_BY_KEY, type Field } from "../lib/columns";
import { cls, cr, isNum, num, pct, titleCase } from "../lib/format";
import { useFetch, useLiveEvents, useStored } from "../lib/hooks";
import { useUniverse } from "../lib/universe";

const TABS = ["Overview", "Ecosystem", "Financials", "News", "Technicals"] as const;
type Tab = (typeof TABS)[number];

/** A metric object from the analysis payload: only `ok` values are shown as numbers. */
const mv = (m: any): number | null => (m && m.status === "ok" && isNum(m.value) ? m.value : null);
const why = (m: any): string | undefined => (m && m.status !== "ok" ? m.reason || m.status : undefined);

export function Company() {
  const { symbol = "" } = useParams();
  const sym = symbol.toUpperCase();
  const nav = useNavigate();
  const [tab, setTab] = useState<Tab>("Overview");
  const [brief, setBrief] = useState(false);
  const { bySymbol } = useUniverse();
  const { data, error, loading, reload } = useFetch((s) => api.company(sym, s), [sym]);
  useEffect(() => { setTab("Overview"); window.scrollTo(0, 0); }, [sym]);

  if (error) return <main className="page"><ErrorBox error={error} onRetry={reload} /></main>;
  if (loading || !data) return <main className="page"><Loading h={60} /><div style={{ height: 20 }} /><Loading h={420} /></main>;

  const live = bySymbol.get(sym) || data.row;
  const a = data.analysis;
  const f = a?.fundamentals;

  return (
    <main className="page">
      <div className="row between" style={{ alignItems: "flex-start", flexWrap: "wrap", gap: 20, marginBottom: 18 }}>
        <div className="stack" style={{ gap: 8 }}>
          <div className="row wrap" style={{ gap: 8 }}>
            <span className="badge ink">{data.symbol}</span>
            {data.industry && <button className="chip white" onClick={() => nav(`/screener?industry=${encodeURIComponent(data.industry!)}`)}>{data.industry}</button>}
            {data.tags.map((t) => <span key={t} className="badge line">{t}</span>)}
          </div>
          <h1 style={{ fontSize: 38 }}>{data.name}</h1>
          <div className="row" style={{ gap: 16, alignItems: "baseline", flexWrap: "wrap" }}>
            <span className="num" style={{ font: "600 34px var(--display)", letterSpacing: -0.6 }}>{num(live?.ltp)}</span>
            <span className={`num ${cls(live?.chg)}`} style={{ fontSize: 16, fontWeight: 600 }}>{pct(live?.chg)} today</span>
            {live && isNum(live.low52) && isNum(live.high52) && isNum(live.ltp) && (
              <span className="row label muted" style={{ gap: 8 }}>52W {num(live.low52, 0)}
                <span className="range" style={{ width: 120 }}><i style={{ left: `calc(${Math.max(0, Math.min(1, (live.ltp - live.low52) / (live.high52 - live.low52 || 1))) * 100}% - 1px)` }} /></span>
                {num(live.high52, 0)}</span>
            )}
          </div>
        </div>
        <div className="row wrap">
          <Notes notes={data.notes} />
          <Star symbol={data.symbol} size={20} />
          <button className="btn outline" onClick={() => setBrief(true)} disabled={data.coverage !== "full"}><Icon name="sparkle" size={16} /> AI brief</button>
          <button className="btn" onClick={() => nav(`/graph/NSE:${data.symbol}`)}><Icon name="graph" size={16} /> Ecosystem</button>
        </div>
      </div>

      <div className="row wrap" style={{ gap: 0, background: "var(--paper)", borderRadius: "var(--r-card)", marginBottom: 18, overflow: "hidden" }}>
        {[
          ["Market cap", cr(f?.market_cap ?? live?.mcap)],
          ["P/E", num(mv(f?.ratios?.pe) ?? live?.pe, 1), why(f?.ratios?.pe)],
          ["P/B", num(mv(f?.ratios?.pb) ?? live?.pb, 1), why(f?.ratios?.pb)],
          ["ROE", isNum(mv(f?.ratios?.roe)) ? `${num(mv(f?.ratios?.roe), 1)}%` : "–", why(f?.ratios?.roe)],
          ["ROCE", isNum(mv(f?.ratios?.roce)) ? `${num(mv(f?.ratios?.roce), 1)}%` : "–", why(f?.ratios?.roce)],
          ["Sales YoY", pct(mv(f?.momentum?.revenue_yoy), 1)],
          ["Profit YoY", pct(mv(f?.momentum?.net_income_yoy), 1)],
          ["1Y", pct(live?.r1y, 1)],
          ["Turnover", cr(live?.turnover)],
        ].map(([k, v, w], i) => (
          <div key={k as string} style={{ padding: "14px 20px", borderLeft: i ? "1px solid var(--hairline)" : 0, flex: "1 1 120px" }} title={w as string | undefined}>
            <div className="label muted">{k}</div>
            <div className="num" style={{ font: "600 17px var(--display)", letterSpacing: -0.3 }}>{v}</div>
          </div>
        ))}
      </div>

      <div className="tabs" style={{ marginBottom: 18 }}>
        {TABS.map((t) => <button key={t} className={`tab${tab === t ? " on" : ""}`} onClick={() => setTab(t)}>{t}{t === "Ecosystem" && data.graph.links ? ` · ${data.graph.links}` : ""}</button>)}
      </div>

      {tab === "Overview" && <Overview c={data} goTab={setTab} />}
      {tab === "Ecosystem" && <EcosystemTab symbol={data.symbol} big />}
      {tab === "Financials" && <Financials c={data} />}
      {tab === "News" && <CompanyNews symbol={data.symbol} limit={300} />}
      {tab === "Technicals" && <Technicals c={data} />}
      {brief && <BriefSheet symbol={data.symbol} onClose={() => setBrief(false)} />}
    </main>
  );
}

function Overview({ c, goTab }: { c: C; goTab: (t: Tab) => void }) {
  const nav = useNavigate();
  const { bySymbol } = useUniverse();
  const [sort, setSort] = useState<Sort>([{ key: "mcap", dir: -1 }]);
  const peers = useMemo(() => c.peers.map((p) => bySymbol.get(p.symbol) || p), [c.peers, bySymbol]);
  const ideas = useFetch((s) => api.ideas(s), [c.symbol]);
  const mine = useMemo(() => (ideas.data?.ideas || []).filter((i) => i.symbol === c.symbol), [ideas.data, c.symbol]);
  const levels: Level[] = useMemo(() => {
    const p = mine.find((i) => i.plan)?.plan;
    if (p) return [
      ...(isNum(p.entry) ? [{ price: p.entry, label: "Entry", kind: "entry" as const }] : []),
      ...(isNum(p.stop) ? [{ price: p.stop, label: "Stop", kind: "stop" as const }] : []),
      ...p.targets.map((t, k) => ({ price: t.price, label: `T${k + 1}`, kind: "target" as const })),
    ];
    const w = mine.find((i) => i.kind === "watch" && isNum(i.trigger_level));
    return w ? [{ price: w.trigger_level!, label: "Trigger", kind: "trigger" as const }] : [];
  }, [mine]);
  const peerCols = useMemo(() => ["symbol", "name", "ltp", "chg", "r3m", "mcap", "pe", "roe", "rev_yoy", "links"].map((k) => FIELD_BY_KEY.get(k)!) as Field[], []);
  const t = c.analysis?.technicals;
  const f = c.analysis?.fundamentals;
  const r = c.row;
  return (
    <div className="grid">
      {mine.length > 0 && <CompanyIdeas ideas={mine} evidence={ideas.data!.evidence} />}
      <div className="split">
        <section className="card"><PriceChart symbol={c.symbol} height={400} levels={levels} /></section>
        <section className="card">
          <div className="card-head"><h3>Key stats</h3></div>
          <div className="stats">
            <Stat k="Net margin" v={pctv(mv(f?.ratios?.net_margin))} />
            <Stat k="Op margin" v={pctv(mv(f?.ratios?.op_margin))} />
            <Stat k="Debt / equity" v={num(mv(f?.ratios?.debt_equity), 2)} t={why(f?.ratios?.debt_equity)} />
            <Stat k="Interest cover" v={num(mv(f?.ratios?.interest_coverage), 1)} t={why(f?.ratios?.interest_coverage)} />
            <Stat k="EV / EBITDA" v={num(mv(f?.ratios?.ev_ebitda), 1)} t={why(f?.ratios?.ev_ebitda)} />
            <Stat k="FCF yield" v={pctv(mv(f?.ratios?.fcf_yield))} />
            <Stat k="P/S" v={num(mv(f?.ratios?.ps), 1)} />
            <Stat k="Net debt" v={cr(mv(f?.ratios?.net_debt))} />
            <Stat k="RSI 14" v={num(t?.rsi14, 0)} />
            <Stat k="Trend" v={titleCase(t?.trend) || "–"} />
            <Stat k="1M / 3M" v={<><span className={cls(r?.r1m)}>{pct(r?.r1m, 1)}</span> / <span className={cls(r?.r3m)}>{pct(r?.r3m, 1)}</span></>} />
            <Stat k="6M / 1Y" v={<><span className={cls(r?.r6m)}>{pct(r?.r6m, 1)}</span> / <span className={cls(r?.r1y)}>{pct(r?.r1y, 1)}</span></>} />
            <Stat k="ADV 20D" v={cr(r?.adv)} />
            <Stat k="Volume ×" v={isNum(r?.vol_ratio) ? `${r!.vol_ratio!.toFixed(1)}×` : "–"} />
          </div>
          {c.analysis?.earnings?.last && (
            <div className="label muted" style={{ marginTop: 14 }}>
              Last results {new Date(c.analysis.earnings.last.time).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}
              {isNum(c.analysis.earnings.last.surprise_pct) && <> · EPS surprise <span className={cls(c.analysis.earnings.last.surprise_pct)}>{pct(c.analysis.earnings.last.surprise_pct, 1)}</span></>}
            </div>
          )}
        </section>
      </div>

      <div className="split">
        <section className="card flush">
          <div className="card-head">
            <h3>Ecosystem</h3>
            <div className="row" style={{ gap: 14 }}>
              <button className="dot-link" onClick={() => goTab("Ecosystem")}><span>All connections</span></button>
              <button className="dot-link" onClick={() => nav(`/graph/NSE:${c.symbol}`)}><span>Open canvas</span></button>
            </div>
          </div>
          <EcosystemSummary symbol={c.symbol} />
        </section>
        <section className="card" style={{ display: "flex", flexDirection: "column", maxHeight: 560 }}>
          <div className="card-head" style={{ marginBottom: 0 }}><h3>Latest news</h3><button className="dot-link" onClick={() => goTab("News")}><span>All news</span></button></div>
          <div className="scroll-y"><CompanyNews symbol={c.symbol} limit={25} compact /></div>
        </section>
      </div>

      <section className="card flush">
        <div className="card-head" style={{ paddingBottom: 12 }}><h3>Peers in {c.industry || "industry"}</h3></div>
        <DataGrid rows={peers} cols={peerCols} sort={sort} onSort={setSort} rowKey={(p) => p.symbol} selected={c.symbol}
          onRow={(p) => nav(`/c/${p.symbol}`)} height={Math.min(420, 40 + c.peers.length * 34)} />
      </section>
    </div>
  );
}

const RISK_KEY = "mint.ideas.risk";

/** This stock's live ideas: setup plans with position size, watch triggers, catalysts, triggers, screens. */
function CompanyIdeas({ ideas, evidence }: { ideas: Idea[]; evidence: Record<string, { verdict: string; label: string }> }) {
  const nav = useNavigate();
  const [risk] = useStored(RISK_KEY, 10000);
  return (
    <section className="card">
      <div className="card-head">
        <div className="row" style={{ gap: 10 }}><i className="live-dot on" /><h3>Ideas on this stock</h3><span className="label muted">{ideas.length}</span></div>
        <button className="dot-link" onClick={() => nav(`/ideas?open=${encodeURIComponent(ideas[0].id)}&kind=${ideas[0].kind}`)}><span>Open in Ideas</span></button>
      </div>
      <div className="idea-strip">
        {ideas.slice(0, 4).map((i) => {
          const p = i.plan;
          const qty = p && isNum(p.entry) && isNum(p.stop) && p.entry > p.stop ? Math.floor(risk / (p.entry - p.stop)) : null;
          const ev = evidence[i.evidence];
          return (
            <div key={i.id} className="idea-card" onClick={() => nav(`/ideas?open=${encodeURIComponent(i.id)}&kind=${i.kind}`)}>
              <div className="row between" style={{ marginBottom: 6 }}>
                <span className={`badge ${i.kind === "setup" ? "ink" : i.direction === "long" ? "up" : i.direction === "short" ? "dn" : ""}`}>{i.title}</span>
                {ev && <span className="micro faint" title={ev.label}>{ev.verdict === "edge" ? "tested · edge" : ev.verdict === "no_edge" ? "tested · no edge" : "untested"}</span>}
              </div>
              {p ? (
                <>
                  <div className="row between label">
                    <span><span className="faint">Entry </span><b className="num">{num(p.entry)}</b></span>
                    <span><span className="faint">Stop </span><b className="num dn">{num(p.stop)}</b></span>
                    <span><span className="faint">T1 </span><b className="num up">{num(p.targets[0]?.price)}</b></span>
                  </div>
                  <div className="row between label" style={{ marginTop: 4 }}>
                    <span><span className="faint">R:R </span><b className="num">{isNum(p.rr_net) ? p.rr_net.toFixed(2) : "–"}</b></span>
                    <span><span className="faint">Qty </span><b className="num">{qty?.toLocaleString("en-IN") ?? "–"}</b></span>
                    <span className="faint">{i.qualifying ? "qualifying" : p.filter_label}</span>
                  </div>
                </>
              ) : <div className="label muted" style={{ display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}>{i.detail}</div>}
            </div>
          );
        })}
      </div>
    </section>
  );
}

/** Overview-sized ecosystem: the strongest links per side, readable at a glance. */
function EcosystemSummary({ symbol }: { symbol: string }) {
  const nav = useNavigate();
  const { bySymbol } = useUniverse();
  const { data, loading } = useFetch((s) => api.graph(`NSE:${symbol}`, { depth: 1 }, s), [symbol]);
  const cols = useMemo(() => {
    if (!data) return [];
    const g = foldUnits({ ...data, edges: data.edges.filter((e) => e.rel_type !== "industry_member"), nodes: data.nodes.filter((n) => n.type !== "industry") });
    const side = sides(g);
    const byId = new Map(g.nodes.map((n) => [n.id, n]));
    const m = new Map<string, { id: string; e: GEdge }[]>();
    g.edges.forEach((e) => {
      const other = e.source === g.focus ? e.target : e.target === g.focus ? e.source : null;
      if (!other) return;
      const k = side.get(other) || "ally";
      m.set(k, [...(m.get(k) || []), { id: other, e }]);
    });
    return (["up", "down", "rival", "ally"] as const).map((k) => ({
      k, label: SIDE_LABEL[k],
      items: (m.get(k) || []).sort((a, b) => b.e.strength * b.e.confidence - a.e.strength * a.e.confidence).slice(0, 6)
        .map((x) => ({ ...x, n: byId.get(x.id)! })),
      total: (m.get(k) || []).length,
    }));
  }, [data]);
  if (loading) return <div style={{ padding: 20 }}><Loading h={240} /></div>;
  if (!cols.some((c) => c.items.length)) return <div className="empty label">No mapped connections yet.</div>;
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", borderTop: "1px solid var(--hairline)" }} className="eco-summary">
      {cols.map((c, ci) => (
        <div key={c.k} style={{ borderLeft: ci ? "1px solid var(--hairline)" : 0, padding: "12px 0 8px", minWidth: 0 }}>
          <div className="caps" style={{ padding: "0 16px 6px" }}>{c.label} <span className="faint">{c.total}</span></div>
          {c.items.map(({ id, e, n }) => {
            const q = n?.symbol ? bySymbol.get(n.symbol) : undefined;
            return (
              <div key={id} style={{ padding: "6px 16px", cursor: n?.symbol ? "pointer" : "default" }} onClick={() => n?.symbol && nav(`/c/${n.symbol}`)}
                onMouseEnter={(ev) => (ev.currentTarget.style.background = "#f7f7f9")} onMouseLeave={(ev) => (ev.currentTarget.style.background = "")}>
                <div className="row label" style={{ gap: 6 }}>
                  <span className={`ellipsis ${n?.listed ? "sym" : ""}`} style={{ flex: 1 }}>{n?.symbol || n?.label}</span>
                  {q && <span className={`num ${cls(q.chg)}`}>{pct(q.chg, 1)}</span>}
                </div>
                <div className="micro muted ellipsis" style={{ fontSize: 11 }}>{e.label}</div>
              </div>
            );
          })}
          {!c.items.length && <div className="label faint" style={{ padding: "6px 16px" }}>None mapped</div>}
        </div>
      ))}
    </div>
  );
}

const pctv = (v: number | null) => (isNum(v) ? `${num(v, 1)}%` : "–");
function Stat({ k, v, t }: { k: string; v: React.ReactNode; t?: string }) {
  return <div className="stat" title={t}><span className="k">{k}</span><span className="v">{v}</span></div>;
}

/** Embedded ecosystem: the graph plus a grouped list of every connection with its mechanism. */
function EcosystemTab({ symbol, big }: { symbol: string; big?: boolean }) {
  const nav = useNavigate();
  const { bySymbol } = useUniverse();
  const [sel, setSel] = useState<Selection>(null);
  const { data, loading } = useFetch((s) => api.graph(`NSE:${symbol}`, { depth: 1 }, s), [symbol]);
  const g: Graph | null = useMemo(() => (data ? foldUnits({ ...data, edges: data.edges.filter((e) => e.rel_type !== "industry_member"), nodes: data.nodes.filter((n) => n.type !== "industry") }) : null), [data]);
  const side = useMemo(() => (g ? sides(g) : new Map()), [g]);
  const byId = useMemo(() => new Map((g?.nodes || []).map((n) => [n.id, n])), [g]);
  const groups = useMemo(() => {
    if (!g) return [];
    const m = new Map<string, { other: string; e: GEdge }[]>();
    g.edges.forEach((e) => {
      const other = e.source === g.focus ? e.target : e.target === g.focus ? e.source : side.get(e.source) === "unit" ? e.target : side.get(e.target) === "unit" ? e.source : null;
      if (!other || other === g.focus) return;
      const s = side.get(other) || "ally";
      m.set(s, [...(m.get(s) || []), { other, e }]);
    });
    return ["unit", "up", "down", "rival", "ally"].filter((k) => m.get(k)?.length).map((k) => [k, m.get(k)!] as const);
  }, [g, side]);

  if (loading) return <div style={{ padding: 20 }}><Loading h={big ? 600 : 380} /></div>;
  if (!g || g.nodes.length <= 1) return (
    <div className="empty"><h3>Not mapped yet</h3><p className="label">Build it with <code>mint graph-build --symbols {symbol}</code>; it takes about 30 seconds.</p></div>
  );
  return (
    <div style={{ display: "grid", gridTemplateColumns: big ? "minmax(0, 1fr) 420px" : "1fr", gap: 0 }}>
      <div style={{ position: "relative", borderTop: "1px solid var(--hairline)" }}>
        <EcosystemGraph graph={g} layout="ecosystem" impact={null} selected={sel} onSelect={setSel} height={big ? 680 : 420}
          onExpand={(id) => { const n = byId.get(id); if (n?.symbol && n.symbol !== symbol) nav(`/c/${n.symbol}`); else nav(`/graph/${encodeURIComponent(id)}`); }} />
        <button className="btn sm light" style={{ position: "absolute", right: 14, bottom: 14, boxShadow: "var(--shadow-float)" }} onClick={() => nav(`/graph/NSE:${symbol}`)}>
          <Icon name="fit" size={15} /> Open full canvas</button>
      </div>
      {big && (
        <div className="scroll-y" style={{ maxHeight: 680, borderTop: "1px solid var(--hairline)", borderLeft: "1px solid var(--hairline)" }}>
          {groups.map(([k, es]) => (
            <div key={k}>
              <div className="caps" style={{ padding: "14px 18px 6px", position: "sticky", top: 0, background: "var(--paper)" }}>{SIDE_LABEL[k as keyof typeof SIDE_LABEL]} · {es.length}</div>
              {es.map(({ other, e }) => {
                const n = byId.get(other);
                const q = n?.symbol ? bySymbol.get(n.symbol) : undefined;
                return (
                  <div key={e.id} style={{ padding: "9px 18px", borderTop: "1px solid var(--hairline)", cursor: n?.symbol ? "pointer" : "default" }}
                    onClick={() => setSel({ kind: "node", id: other })} onDoubleClick={() => n?.symbol && nav(`/c/${n.symbol}`)}>
                    <div className="row label" style={{ gap: 8 }}>
                      <i style={{ width: 8, height: 8, borderRadius: 4, flex: "none", background: e.sign === "positive" ? "var(--up)" : e.sign === "negative" ? "var(--down)" : "var(--ink-faint)" }} />
                      <span className={n?.listed ? "sym" : ""}>{n?.symbol || n?.label}</span>
                      <span className="grow ellipsis faint">{n?.symbol ? n.label : titleCase(n?.type)}</span>
                      {q && <span className={`num ${cls(q.chg)}`}>{pct(q.chg, 1)}</span>}
                    </div>
                    <div className="label muted" style={{ paddingLeft: 16 }}>{e.label}{e.strength >= 0.8 ? " · core" : ""}</div>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function CompanyNews({ symbol, limit, compact }: { symbol: string; limit: number; compact?: boolean }) {
  const [open, setOpen] = useState<NewsItem | null>(null);
  const [extra, setExtra] = useState<NewsItem[]>([]);
  const { data, loading } = useFetch((s) => api.news({ symbols: [symbol], limit }, s), [symbol, limit]);
  useLiveEvents((e) => { if (e.type === "news") setExtra((x) => [...(e.items || []).filter((n) => n.symbols.includes(symbol)), ...x]); });
  const items = useMemo(() => { const s = new Set<string>(); return [...extra, ...(data?.items || [])].filter((n) => !s.has(n.news_id) && !!s.add(n.news_id)); }, [extra, data]);
  if (loading) return <Loading h={200} />;
  return (
    <div className={compact ? "" : "card flush"}>
      {!items.length && <div className="empty label">No news or filings in the feed yet.</div>}
      <NewsFeed items={items} onOpen={setOpen} compact={compact} />
      {open && <NewsSheet item={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function Financials({ c }: { c: C }) {
  const q = [...c.quarters].sort((a, b) => a.period_end.localeCompare(b.period_end));
  const maxRev = Math.max(...q.map((x) => x.revenue || 0), 1);
  const f = c.analysis?.fundamentals;
  if (!q.length && !f) return <div className="card empty"><h3>No financials</h3><p className="label">This stock is outside the analysed universe.</p></div>;
  return (
    <div className="grid">
      <section className="card flush">
        <div className="card-head" style={{ paddingBottom: 12 }}><h3>Quarterly results</h3><span className="label muted">₹ crore · {(f?.basis || []).join(", ") || "basis unknown"}</span></div>
        <div className="grid-wrap" style={{ borderTop: "1px solid var(--hairline)" }}>
          <table className="data">
            <thead><tr><th>Metric</th>{q.map((x) => <th key={x.period_end} className="r">{new Date(x.period_end).toLocaleDateString("en-IN", { month: "short", year: "2-digit" })}</th>)}</tr></thead>
            <tbody>
              <tr><td className="sym">Revenue</td>{q.map((x) => <td key={x.period_end} className="r"><div className="stack" style={{ gap: 4, alignItems: "flex-end" }}>
                <span className="num">{crn(x.revenue)}</span><i style={{ height: 4, width: `${((x.revenue || 0) / maxRev) * 60}px`, background: "var(--ink)", borderRadius: 2 }} /></div></td>)}</tr>
              <tr><td>Operating profit</td>{q.map((x) => <td key={x.period_end} className="r num">{crn(x.operating_income)}</td>)}</tr>
              <tr><td>OPM</td>{q.map((x) => <td key={x.period_end} className="r num muted">{x.revenue && x.operating_income != null ? `${((x.operating_income / x.revenue) * 100).toFixed(1)}%` : "–"}</td>)}</tr>
              <tr><td className="sym">Net profit</td>{q.map((x) => <td key={x.period_end} className={`r num ${cls(x.net_income)}`}>{crn(x.net_income)}</td>)}</tr>
              <tr><td>NPM</td>{q.map((x) => <td key={x.period_end} className="r num muted">{x.revenue && x.net_income != null ? `${((x.net_income / x.revenue) * 100).toFixed(1)}%` : "–"}</td>)}</tr>
              <tr><td>EPS (diluted)</td>{q.map((x) => <td key={x.period_end} className="r num">{num(x.eps_diluted)}</td>)}</tr>
            </tbody>
          </table>
        </div>
      </section>
      <div className="split">
        <section className="card">
          <div className="card-head"><h3>Ratios</h3></div>
          <div className="stats">
            {Object.entries(f?.ratios || {}).map(([k, m]: [string, any]) => (
              <Stat key={k} k={titleCase(k).replace("Pe", "P/E").replace("Pb", "P/B").replace("Ps", "P/S").replace("Roe", "ROE").replace("Roce", "ROCE").replace("Ev Ebitda", "EV/EBITDA").replace("Fcf", "FCF")}
                t={why(m)} v={m?.status === "ok" ? (m.unit === "INR" ? cr(m.value) : m.unit === "pct" ? `${num(m.value, 1)}%` : num(m.value, 2)) : <span className="faint">n/a</span>} />
            ))}
          </div>
        </section>
        <section className="card">
          <div className="card-head"><h3>Revenue mix</h3>{c.segments[0] && <span className="label muted">{new Date(c.segments[0].period_end).toLocaleDateString("en-IN", { month: "short", year: "numeric" })}</span>}</div>
          {!c.segments.length && <div className="label muted">No segment disclosure.</div>}
          <div className="stack">
            {c.segments.map((s) => (
              <div key={s.segment}>
                <div className="row between label"><span className="ellipsis">{s.segment}</span><span className="num sym">{isNum(s.share) ? `${s.share.toFixed(1)}%` : "–"}</span></div>
                <div style={{ height: 6, background: "var(--page-grey)", borderRadius: 3, marginTop: 4 }}><div style={{ height: 6, width: `${s.share || 0}%`, background: "var(--ink)", borderRadius: 3 }} /></div>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
const crn = (v: number | null) => (isNum(v) ? (v / 1e7).toLocaleString("en-IN", { maximumFractionDigits: 0 }) : "–");

function Technicals({ c }: { c: C }) {
  const a = c.analysis;
  if (!a) return <div className="card empty"><h3>No technical analysis</h3><p className="label">This stock is outside the analysed universe.</p></div>;
  const t = a.technicals || {};
  const p = a.plan || {};
  const s = a.score || {};
  return (
    <div className="split">
      <section className="card">
        <div className="card-head"><h3>Indicators</h3><span className="label muted">as of {a.as_of}</span></div>
        <div className="stats">
          <Stat k="SMA 20" v={num(t.sma20)} /><Stat k="SMA 50" v={num(t.sma50)} /><Stat k="SMA 200" v={num(t.sma200)} />
          <Stat k="RSI 14" v={num(t.rsi14, 1)} /><Stat k="MACD" v={num(t.macd)} /><Stat k="Signal" v={num(t.signal)} />
          <Stat k="ATR 14" v={num(t.atr14)} /><Stat k="ATR %" v={pctv(t.atr_pct)} /><Stat k="Vol ×" v={num(t.vol_ratio, 2)} />
          <Stat k="RS 63D vs NIFTY" v={pct(isNum(t.rs_63) ? t.rs_63 * 100 : null, 1)} /><Stat k="RS 126D" v={pct(isNum(t.rs_126) ? t.rs_126 * 100 : null, 1)} />
          <Stat k="Momentum 6-1" v={pct(isNum(t.mom_126_21) ? t.mom_126_21 * 100 : null, 1)} />
        </div>
        <div className="card-head" style={{ marginTop: 24 }}><h3>Score</h3><span className="num" style={{ font: "600 22px var(--display)" }}>{num(s.total, 0)}</span></div>
        <div className="stack" style={{ gap: 8 }}>
          {(s.components || []).map((x: any) => (
            <div key={x.name} title={x.explanation}>
              <div className="row between label"><span>{titleCase(x.name)} <span className="faint">×{x.weight}</span></span><span className="num">{num(x.score, 0)}</span></div>
              <div style={{ height: 5, background: "var(--page-grey)", borderRadius: 3, marginTop: 3 }}><div style={{ height: 5, width: `${x.score || 0}%`, background: "var(--ink)", borderRadius: 3, opacity: 0.3 + Math.min(x.weight, 1) * 0.7 }} /></div>
            </div>
          ))}
        </div>
      </section>
      <section className="card">
        <div className="card-head"><h3>Swing setup</h3><span className={`badge ${p.status === "qualifying" ? "ink" : ""}`}>{titleCase(p.status)}</span></div>
        {p.setup && p.setup !== "none" ? (
          <div className="stats" style={{ gridTemplateColumns: "1fr" }}>
            <Stat k="Setup" v={titleCase(p.setup)} /><Stat k="Entry" v={num(p.entry)} /><Stat k="Stop" v={num(p.stop)} />
            {(p.targets || []).map((tg: any, i: number) => <Stat key={i} k={`Target ${i + 1}`} v={<>{num(tg.price)} <span className="faint label">{tg.method}</span></>} />)}
            <Stat k="Reward : risk (net of costs)" v={num(p.reward_risk_net, 2)} /><Stat k="Upside / downside" v={`${pct(p.upside_pct, 1)} / ${pct(isNum(p.downside_pct) ? -p.downside_pct : null, 1)}`} />
          </div>
        ) : <p className="muted">{(p.rationale || [])[0] || "No rule-defined setup today."}</p>}
        {(p.failure_modes || []).length > 0 && <><div className="caps" style={{ marginTop: 18 }}>What would break it</div><ul className="label" style={{ paddingLeft: 18 }}>{p.failure_modes.map((m: string) => <li key={m}>{m}</li>)}</ul></>}
      </section>
    </div>
  );
}

function BriefSheet({ symbol, onClose }: { symbol: string; onClose: () => void }) {
  const [state, setState] = useState<{ res: any; err: string | null; loading: boolean }>({ res: null, err: null, loading: true });
  useEffect(() => {
    api.research(symbol).then((res) => setState({ res, err: null, loading: false })).catch((e) => setState({ res: null, err: String(e.message || e), loading: false }));
  }, [symbol]);
  const o = state.res?.output || state.res?.review || state.res;
  return (
    <Sheet title={`${symbol} research brief`} sub="Claude reviews the stored facts for this company. It argues; it doesn't predict prices." onClose={onClose}>
      {state.loading && <div className="card row"><span className="spinner" /> Thinking it through (about 15 seconds)…</div>}
      {state.err && <div className="card dn">{state.err}</div>}
      {o?.thesis && (
        <>
          <div className="card"><div className="caps" style={{ marginBottom: 6 }}>Thesis</div><p style={{ margin: 0 }}>{o.thesis}</p>
            <div className="row" style={{ marginTop: 10 }}><span className="badge ink">{titleCase(o.stance)}</span></div></div>
          <div className="card"><div className="caps up" style={{ marginBottom: 6 }}>Supporting</div><ul style={{ margin: 0, paddingLeft: 18 }}>{(o.supporting || []).map((p: any, i: number) => <li key={i} style={{ marginBottom: 6 }}>{p.point}</li>)}</ul></div>
          <div className="card"><div className="caps dn" style={{ marginBottom: 6 }}>Risks</div><ul style={{ margin: 0, paddingLeft: 18 }}>{(o.risks || []).map((p: any, i: number) => <li key={i} style={{ marginBottom: 6 }}>{p.point}</li>)}</ul></div>
          <div className="card"><div className="caps" style={{ marginBottom: 6 }}>Would change my mind</div><ul style={{ margin: 0, paddingLeft: 18 }}>{(o.invalidation_conditions || []).map((p: string, i: number) => <li key={i} style={{ marginBottom: 6 }}>{p}</li>)}</ul></div>
        </>
      )}
    </Sheet>
  );
}
