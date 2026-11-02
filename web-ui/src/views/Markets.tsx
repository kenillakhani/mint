import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { DataGrid, type Sort } from "../components/DataGrid";
import { NewsFeed, NewsSheet } from "../components/News";
import { MarketMap, type Group } from "../components/Treemap";
import { ErrorBox, Loading, Spark } from "../components/bits";
import { api, type Idea, type NewsItem, type Row } from "../lib/api";
import { FIELD_BY_KEY, type Field } from "../lib/columns";
import { cls, isNum, num, pct } from "../lib/format";
import { useFetch, useLiveEvents, useStored } from "../lib/hooks";
import { useUniverse } from "../lib/universe";

const PERIODS = [["chg", "1D"], ["r1w", "1W"], ["r1m", "1M"], ["r3m", "3M"]] as const;
type Period = (typeof PERIODS)[number][0];

const MOVERS: { key: string; label: string; pick: (rs: Row[]) => Row[]; sort: Sort; cols: string[] }[] = [
  { key: "gain", label: "Gainers", pick: (rs) => rs.filter((r) => isNum(r.chg) && r.chg > 0), sort: [{ key: "chg", dir: -1 }], cols: ["symbol", "name", "ltp", "chg", "vol_ratio", "mcap"] },
  { key: "lose", label: "Losers", pick: (rs) => rs.filter((r) => isNum(r.chg) && r.chg < 0), sort: [{ key: "chg", dir: 1 }], cols: ["symbol", "name", "ltp", "chg", "vol_ratio", "mcap"] },
  { key: "active", label: "Most active", pick: (rs) => rs.filter((r) => isNum(r.turnover)), sort: [{ key: "turnover", dir: -1 }], cols: ["symbol", "name", "ltp", "chg", "turnover", "mcap"] },
  { key: "high", label: "Near 52W high", pick: (rs) => rs.filter((r) => isNum(r.from_high) && r.from_high > -2), sort: [{ key: "from_high", dir: -1 }], cols: ["symbol", "name", "ltp", "chg", "from_high", "r3m"] },
  { key: "vol", label: "Volume spikes", pick: (rs) => rs.filter((r) => isNum(r.vol_ratio) && r.vol_ratio >= 1.8), sort: [{ key: "vol_ratio", dir: -1 }], cols: ["symbol", "name", "ltp", "chg", "vol_ratio", "turnover"] },
];

export function Markets() {
  const nav = useNavigate();
  const { rows, loading, error, reload } = useUniverse();
  const market = useFetch((s) => api.market(s), []);
  useLiveEvents((e) => { if (e.type === "indices") market.reload(); });
  const [period, setPeriod] = useStored<Period>("mint.markets.period", "chg");
  const [mover, setMover] = useState("gain");
  const [scope, setScope] = useStored("mint.markets.scope", "n500");

  const universe = useMemo(() => rows.filter((r) => (scope === "all" ? true : r.tags.includes("N500"))), [rows, scope]);

  const groups: Group[] = useMemo(() => {
    const m = new Map<string, Group>();
    universe.forEach((r) => {
      if (!r.industry || !isNum(r.mcap)) return;
      const g = m.get(r.industry) || { key: r.industry, label: r.industry, tiles: [] };
      g.tiles.push({ key: r.symbol, label: r.symbol, value: r.mcap, change: r[period], name: r.name, ltp: r.ltp });
      m.set(r.industry, g);
    });
    return [...m.values()];
  }, [universe, period]);

  const breadth = useMemo(() => {
    const ch = universe.map((r) => r.chg).filter(isNum);
    return { up: ch.filter((c) => c > 0).length, down: ch.filter((c) => c < 0).length, flat: ch.filter((c) => c === 0).length };
  }, [universe]);

  const m = MOVERS.find((x) => x.key === mover)!;
  const moverCols = useMemo(() => m.cols.map((k) => FIELD_BY_KEY.get(k)!) as Field[], [m]);
  const moverRows = useMemo(() => m.pick(universe.filter((r) => (r.adv ?? 0) > 5e7 || r.tags.includes("N500"))), [m, universe]);
  const [sort, setSort] = useState<Sort>(m.sort);
  const pickMover = (k: string) => { setMover(k); setSort(MOVERS.find((x) => x.key === k)!.sort); };

  const total = breadth.up + breadth.down + breadth.flat || 1;

  return (
    <main className="page">
      <div className="index-grid">
        {market.loading && !market.data && Array.from({ length: 7 }).map((_, i) => <div key={i} className="skeleton" style={{ height: 84 }} />)}
        {(market.data?.indices || []).slice(0, 7).map((i) => (
          <div key={i.name} className="card" style={{ padding: "12px 16px", minWidth: 0 }}>
            <div className="label muted ellipsis">{i.name}</div>
            <div className="row between" style={{ alignItems: "flex-end", marginTop: 2 }}>
              <div>
                <div className="num" style={{ font: "600 19px var(--display)", letterSpacing: -0.4 }}>{num(i.last)}</div>
                <div className={`num label ${cls(i.pct_change)}`}>{isNum(i.change) ? `${i.change > 0 ? "+" : ""}${num(i.change)}` : ""} {pct(i.pct_change)}</div>
              </div>
              {i.spark && <Spark values={i.spark} width={56} height={28} />}
            </div>
          </div>
        ))}
      </div>

      <div className="split">
        <div className="grid">
          <TopIdeas />
          <section className="card flush">
            <div className="card-head" style={{ paddingBottom: 8 }}>
              <h3>Market map</h3>
              <div className="row">
                <div className="seg">{[["n500", "NIFTY 500"], ["all", "All NSE"]].map(([k, l]) => <button key={k} className={scope === k ? "on" : ""} onClick={() => setScope(k)}>{l}</button>)}</div>
                <div className="seg">{PERIODS.map(([k, l]) => <button key={k} className={period === k ? "on" : ""} onClick={() => setPeriod(k)}>{l}</button>)}</div>
              </div>
            </div>
            {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !rows.length ? <Loading h={460} /> : (
              <MarketMap groups={groups} height={480} scale={period === "chg" ? 3 : period === "r1w" ? 6 : 12}
                periodLabel={PERIODS.find((p) => p[0] === period)![1]} onStock={(k) => nav(`/c/${k}`)} />
            )}
            <div className="row" style={{ padding: "12px 20px", gap: 14 }}>
              <span className="label"><b className="up">{breadth.up}</b> advancing</span>
              <div style={{ flex: 1, height: 6, borderRadius: 3, overflow: "hidden", display: "flex", background: "var(--hairline)" }}>
                <i style={{ width: `${(breadth.up / total) * 100}%`, background: "var(--up)" }} />
                <i style={{ width: `${(breadth.flat / total) * 100}%`, background: "var(--panel-grey)" }} />
                <i style={{ width: `${(breadth.down / total) * 100}%`, background: "var(--down)" }} />
              </div>
              <span className="label"><b className="dn">{breadth.down}</b> declining</span>
            </div>
          </section>

          <section className="card flush">
            <div className="card-head" style={{ paddingBottom: 12 }}>
              <div className="tabs">{MOVERS.map((x) => <button key={x.key} className={`tab${mover === x.key ? " on" : ""}`} onClick={() => pickMover(x.key)}>{x.label}</button>)}</div>
              <button className="dot-link" onClick={() => nav("/screener")}><span>Open screener</span></button>
            </div>
            <DataGrid rows={moverRows.slice(0, 400)} cols={moverCols} sort={sort} onSort={setSort} rowKey={(r) => r.symbol} height={460}
              onRow={(r) => nav(`/c/${r.symbol}`)} />
          </section>
        </div>
        <LiveRail />
      </div>
    </main>
  );
}

function TopIdeas() {
  const nav = useNavigate();
  const { data } = useFetch((s) => api.ideas(s), []);
  if (!data) return <div className="skeleton" style={{ height: 170 }} />;
  const picks: Idea[] = [...data.ideas.filter((i) => i.kind === "setup"), ...data.ideas.filter((i) => i.kind === "watch")].slice(0, 4);
  const c = data.counts;
  return (
    <section className="card">
      <div className="card-head">
        <div className="row" style={{ gap: 12 }}>
          <h3>Trade ideas now</h3>
          <span className="label muted">{data.live ? "live session" : `as of ${data.session}`}</span>
        </div>
        <div className="row wrap" style={{ gap: 6 }}>
          {([["setup", "setups"], ["watch", "setting up"], ["catalyst", "catalysts"], ["trigger", "live triggers"]] as const).map(([k, l]) => (
            <button key={k} className="chip" onClick={() => nav(`/ideas?kind=${k}`)}><b className="num">{c[k] || 0}</b> {l}</button>
          ))}
          <button className="dot-link" style={{ marginLeft: 6 }} onClick={() => nav("/ideas")}><span>All ideas</span></button>
        </div>
      </div>
      <div className="idea-strip">
        {picks.map((i) => (
          <div key={i.id} className="idea-card" onClick={() => nav(`/ideas?kind=${i.kind}&open=${encodeURIComponent(i.id)}`)}>
            <div className="row between"><span className="sym">{i.symbol}</span><span className={`num label ${cls(i.chg)}`}>{pct(i.chg)}</span></div>
            <div className="row" style={{ gap: 6, margin: "6px 0 8px" }}>
              <span className="badge up">{i.title}</span>
              {i.kind === "setup" && <span className="badge line">{i.qualifying ? "Qualifying" : i.plan?.filter_label}</span>}
            </div>
            {i.plan ? (
              <div className="row between label">
                <span><span className="faint">Entry </span><b className="num">{num(i.plan.entry)}</b></span>
                <span><span className="faint">Stop </span><b className="num dn">{num(i.plan.stop)}</b></span>
                <span><span className="faint">T1 </span><b className="num up">{num(i.plan.targets[0]?.price)}</b></span>
                <span><span className="faint">R:R </span><b className="num">{isNum(i.plan.rr_net) ? i.plan.rr_net.toFixed(1) : "–"}</b></span>
              </div>
            ) : <div className="label muted ellipsis">Trigger above <b className="num">{num(i.trigger_level)}</b> · {isNum(i.trigger_level) && isNum(i.ltp) ? `${((i.trigger_level / i.ltp - 1) * 100).toFixed(1)}% away` : ""}</div>}
          </div>
        ))}
        {!picks.length && <div className="label muted">No setups right now. Catalysts and triggers are on the Ideas page.</div>}
      </div>
    </section>
  );
}

function LiveRail() {
  const nav = useNavigate();
  const [open, setOpen] = useState<NewsItem | null>(null);
  const [extra, setExtra] = useState<NewsItem[]>([]);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const { data, error } = useFetch((s) => api.news({ limit: 60 }, s), []);
  useLiveEvents((e) => {
    if (e.type !== "news" || !e.items?.length) return;
    setExtra((x) => [...e.items!, ...x].slice(0, 100));
    setFresh(new Set(e.items.map((n) => n.news_id)));
  });
  const items = useMemo(() => {
    const seen = new Set<string>();
    return [...extra, ...(data?.items || [])].filter((n) => (seen.has(n.news_id) ? false : (seen.add(n.news_id), true))).slice(0, 80);
  }, [extra, data]);
  return (
    <aside className="card" style={{ position: "sticky", top: 84, maxHeight: "calc(100vh - 104px)", display: "flex", flexDirection: "column", padding: "18px 20px 0" }}>
      <div className="card-head" style={{ marginBottom: 4 }}>
        <div className="row"><i className="live-dot on" /><h3>Live wire</h3></div>
        <button className="dot-link" onClick={() => nav("/news")}><span>All news</span></button>
      </div>
      <div className="scroll-y" style={{ flex: 1 }}>
        {error && <div className="label muted">{error}</div>}
        {!data && !error && <Loading h={300} />}
        <NewsFeed items={items} onOpen={setOpen} fresh={fresh} compact />
      </div>
      {open && <NewsSheet item={open} onClose={() => setOpen(null)} />}
    </aside>
  );
}
