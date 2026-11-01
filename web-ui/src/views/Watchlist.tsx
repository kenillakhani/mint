import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { DataGrid, type Sort } from "../components/DataGrid";
import { NewsFeed, NewsSheet } from "../components/News";
import { api, type NewsItem } from "../lib/api";
import { FIELD_BY_KEY, type Field } from "../lib/columns";
import { cls, isNum, pct } from "../lib/format";
import { useFetch, useLiveEvents, useWatchlist } from "../lib/hooks";
import { useUniverse } from "../lib/universe";

const COLS = ["star", "symbol", "name", "ltp", "chg", "r1w", "r1m", "r3m", "range52", "mcap", "pe", "rev_yoy", "rsi", "trend", "links"];

export function Watchlist() {
  const nav = useNavigate();
  const wl = useWatchlist();
  const { rows } = useUniverse();
  const [sort, setSort] = useState<Sort>([{ key: "chg", dir: -1 }]);
  const [open, setOpen] = useState<NewsItem | null>(null);
  const [extra, setExtra] = useState<NewsItem[]>([]);
  const mine = useMemo(() => rows.filter((r) => wl.includes(r.symbol)), [rows, wl]);
  const cols = useMemo(() => COLS.map((k) => FIELD_BY_KEY.get(k)!) as Field[], []);
  const news = useFetch((s) => (wl.length ? api.news({ symbols: wl, limit: 80 }, s) : Promise.resolve({ items: [], sources: [], live: false })), [wl.join(",")]);
  useLiveEvents((e) => { if (e.type === "news") setExtra((x) => [...(e.items || []).filter((n) => n.symbols.some((s) => wl.includes(s))), ...x]); });
  const items = useMemo(() => { const s = new Set<string>(); return [...extra, ...(news.data?.items || [])].filter((n) => !s.has(n.news_id) && !!s.add(n.news_id)); }, [extra, news.data]);
  const avg = useMemo(() => { const c = mine.map((r) => r.chg).filter(isNum); return c.length ? c.reduce((a, b) => a + b, 0) / c.length : null; }, [mine]);

  return (
    <main className="page">
      <div className="page-head">
        <div><h1>Watchlist</h1><p>{mine.length} companies{avg != null && <> · average today <span className={cls(avg)}>{pct(avg)}</span></>}. Star any company to add it.</p></div>
      </div>
      {!wl.length ? (
        <div className="card empty"><h3>Nothing starred yet</h3><p className="label">Use the ☆ on any row or company page. Your list stays in this browser.</p>
          <button className="btn sm" onClick={() => nav("/screener")}>Find companies</button></div>
      ) : (
        <div className="split">
          <section className="card flush">
            <DataGrid rows={mine} cols={cols} sort={sort} onSort={setSort} rowKey={(r) => r.symbol} onRow={(r) => nav(`/c/${r.symbol}`)} height={Math.min(720, 44 + mine.length * 34)} />
          </section>
          <aside className="card" style={{ maxHeight: "calc(100vh - 180px)", display: "flex", flexDirection: "column" }}>
            <div className="card-head" style={{ marginBottom: 0 }}><h3>Watchlist wire</h3></div>
            <div className="scroll-y"><NewsFeed items={items} onOpen={setOpen} compact />{!items.length && <div className="empty label">No news for these companies yet.</div>}</div>
          </aside>
        </div>
      )}
      {open && <NewsSheet item={open} onClose={() => setOpen(null)} />}
    </main>
  );
}
