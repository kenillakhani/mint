import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { DataGrid, type Sort } from "../components/DataGrid";
import { NewsFeed, NewsSheet } from "../components/News";
import { Treemap } from "../components/Treemap";
import { ErrorBox, Loading, Spark } from "../components/bits";
import { api, type NewsItem, type Row } from "../lib/api";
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
  const [mapMode, setMapMode] = useStored("mint.markets.map", "sectors");
  const [mover, setMover] = useState("gain");
  const [scope, setScope] = useStored("mint.markets.scope", "n500");

  const universe = useMemo(() => rows.filter((r) => (scope === "all" ? true : r.tags.includes("N500"))), [rows, scope]);

  const sectorTiles = useMemo(() => {
    // cap-weighted change; the weight only counts stocks that have a value for the period
    const m = new Map<string, { mcap: number; w: number; wm: number; n: number }>();
    universe.forEach((r) => {
      if (!r.industry || !isNum(r.mcap)) return;
      const v = r[period];
      const x = m.get(r.industry) || { mcap: 0, w: 0, wm: 0, n: 0 };
      x.mcap += r.mcap; x.n += 1;
      if (isNum(v)) { x.w += v * r.mcap; x.wm += r.mcap; }
      m.set(r.industry, x);
    });
    return [...m.entries()].map(([k, x]) => ({ key: k, label: k, value: x.mcap, change: x.wm ? x.w / x.wm : null, sub: `${x.n} stocks` }));
  }, [universe, period]);

  const stockTiles = useMemo(() => universe.filter((r) => isNum(r.mcap)).sort((a, b) => b.mcap! - a.mcap!).slice(0, 160)
    .map((r) => ({ key: r.symbol, label: r.symbol, value: r.mcap!, change: r[period], sub: r.name })), [universe, period]);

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
      <div className="chip-scroll" style={{ gap: 12, marginBottom: 20, paddingBottom: 2 }}>
        {market.loading && !market.data && Array.from({ length: 6 }).map((_, i) => <div key={i} className="skeleton" style={{ minWidth: 200, height: 92 }} />)}
        {(market.data?.indices || []).slice(0, 14).map((i) => (
          <div key={i.name} className="card" style={{ minWidth: 200, padding: "14px 18px", flex: "none" }}>
            <div className="label muted ellipsis" style={{ maxWidth: 170 }}>{i.name}</div>
            <div className="row between" style={{ alignItems: "flex-end", marginTop: 2 }}>
              <div>
                <div className="num" style={{ font: "600 20px var(--display)", letterSpacing: -0.4 }}>{num(i.last)}</div>
                <div className={`num label ${cls(i.pct_change)}`}>{isNum(i.change) ? `${i.change > 0 ? "+" : ""}${num(i.change)}` : ""} {pct(i.pct_change)}</div>
              </div>
              {i.spark && <Spark values={i.spark} width={70} height={30} />}
            </div>
          </div>
        ))}
      </div>

      <div className="split">
        <div className="grid">
          <section className="card flush">
            <div className="card-head" style={{ paddingBottom: 14 }}>
              <div className="row" style={{ gap: 14 }}>
                <h3>Market map</h3>
                <div className="seg">{[["sectors", "Sectors"], ["stocks", "Stocks"]].map(([k, l]) => <button key={k} className={mapMode === k ? "on" : ""} onClick={() => setMapMode(k)}>{l}</button>)}</div>
              </div>
              <div className="row">
                <div className="seg">{[["n500", "NIFTY 500"], ["all", "All NSE"]].map(([k, l]) => <button key={k} className={scope === k ? "on" : ""} onClick={() => setScope(k)}>{l}</button>)}</div>
                <div className="seg">{PERIODS.map(([k, l]) => <button key={k} className={period === k ? "on" : ""} onClick={() => setPeriod(k)}>{l}</button>)}</div>
              </div>
            </div>
            {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !rows.length ? <Loading h={420} /> : (
              <Treemap height={420} scale={period === "chg" ? 3 : period === "r1w" ? 6 : 12}
                tiles={mapMode === "sectors" ? sectorTiles : stockTiles}
                onPick={(t) => nav(mapMode === "sectors" ? `/screener?industry=${encodeURIComponent(t.key)}` : `/c/${t.key}`)} />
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
