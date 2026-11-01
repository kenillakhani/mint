import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { NewsFeed, NewsSheet } from "../components/News";
import { ErrorBox, Loading } from "../components/bits";
import { api, type NewsItem } from "../lib/api";
import { titleCase } from "../lib/format";
import { useHotkey, useLiveEvents, useStored, useWatchlist } from "../lib/hooks";
import { useUniverse } from "../lib/universe";

const CATEGORIES = ["financial_results", "order_win", "acquisition_or_merger", "capital_raise", "management_change", "credit_rating",
  "corporate_action", "board_outcome", "regulatory_or_legal", "insider_or_sast", "press_release", "investor_meet"];

type Filters = { q: string; kinds: string[]; sources: string[]; categories: string[]; materiality: string; watch: boolean; tagged: boolean; industry: string };
const EMPTY: Filters = { q: "", kinds: [], sources: [], categories: [], materiality: "", watch: false, tagged: false, industry: "" };

export function News() {
  const wl = useWatchlist();
  const { rows } = useUniverse();
  const [f, setF] = useStored<Filters>("mint.news.filters", EMPTY);
  const [q, setQ] = useState(f.q);
  const [items, setItems] = useState<NewsItem[]>([]);
  const [sources, setSources] = useState<{ source: string; label: string; n: number }[]>([]);
  const [loading, setLoading] = useState(true);
  const [more, setMore] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<NewsItem[]>([]);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<NewsItem | null>(null);
  const [cursor, setCursor] = useState(-1);
  const listRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => { const t = setTimeout(() => setF((x) => ({ ...x, q })), 250); return () => clearTimeout(t); }, [q, setF]);

  const industries = useMemo(() => [...new Set(rows.map((r) => r.industry).filter(Boolean) as string[])].sort(), [rows]);
  const industrySyms = useMemo(() => (f.industry ? rows.filter((r) => r.industry === f.industry).map((r) => r.symbol) : []), [rows, f.industry]);

  const params = useCallback((before?: string) => ({
    limit: 150, before, q: f.q || undefined, kinds: f.kinds, sources: f.sources, categories: f.categories, materiality: f.materiality || undefined,
    symbols: f.watch ? wl : f.industry ? industrySyms : undefined,
  }), [f, wl, industrySyms]);

  const local = useCallback((n: NewsItem) => {
    if (f.tagged && !n.symbols.length) return false;
    if (f.watch && !n.symbols.some((s) => wl.includes(s))) return false;
    return true;
  }, [f.tagged, f.watch, wl]);

  useEffect(() => {
    if (f.watch && !wl.length) { setItems([]); setLoading(false); setMore(false); return; }
    const ac = new AbortController();
    setLoading(true); setError(null); setPending([]); setCursor(-1);
    api.news(params(), ac.signal).then((d) => { setItems(d.items); setSources(d.sources); setMore(d.items.length >= 150); })
      .catch((e) => !ac.signal.aborted && setError(String(e.message || e))).finally(() => !ac.signal.aborted && setLoading(false));
    return () => ac.abort();
  }, [params, f.watch, wl.length]);

  const matches = useCallback((n: NewsItem) => {
    if (f.kinds.length && !f.kinds.includes(n.kind)) return false;
    if (f.sources.length && !f.sources.includes(n.source)) return false;
    if (f.categories.length && !f.categories.includes(n.category || "")) return false;
    if (f.materiality === "high" && n.materiality !== "high") return false;
    if (f.materiality === "medium" && !["high", "medium"].includes(n.materiality || "")) return false;
    if (f.industry && !n.symbols.some((s) => industrySyms.includes(s))) return false;
    if (f.q && !`${n.title} ${n.summary || ""} ${n.symbols.join(" ")}`.toLowerCase().includes(f.q.toLowerCase())) return false;
    return local(n);
  }, [f, industrySyms, local]);

  useLiveEvents((e) => {
    if (e.type !== "news" || !e.items?.length) return;
    const ok = e.items.filter(matches);
    if (!ok.length) return;
    if ((listRef.current?.scrollTop || 0) < 40 && window.scrollY < 200) {
      setItems((x) => [...ok, ...x]);
      setFresh(new Set(ok.map((n) => n.news_id)));
    } else setPending((p) => [...ok, ...p]);
  });

  const loadMore = () => {
    const last = items[items.length - 1];
    if (!last?.published_at || !more) return;
    api.news(params(last.published_at)).then((d) => { setItems((x) => [...x, ...d.items.filter((n) => !x.some((y) => y.news_id === n.news_id))]); setMore(d.items.length >= 150); });
  };

  const shown = useMemo(() => items.filter(local), [items, local]);
  useHotkey("j", () => setCursor((c) => Math.min(c + 1, shown.length - 1)));
  useHotkey("k", () => setCursor((c) => Math.max(c - 1, 0)));
  useHotkey("Enter", () => cursor >= 0 && shown[cursor] && setOpen(shown[cursor]));
  useHotkey("f", (e) => { e.preventDefault(); searchRef.current?.focus(); });
  useEffect(() => {
    if (cursor < 0 || !shown[cursor]) return;
    listRef.current?.querySelector(`[data-news="${CSS.escape(shown[cursor].news_id)}"]`)?.scrollIntoView({ block: "nearest" });
  }, [cursor, shown]);

  const toggle = (k: "kinds" | "sources" | "categories", v: string) => setF((x) => ({ ...x, [k]: x[k].includes(v) ? x[k].filter((y) => y !== v) : [...x[k], v] }));
  const nActive = f.kinds.length + f.sources.length + f.categories.length + (f.materiality ? 1 : 0) + (f.watch ? 1 : 0) + (f.tagged ? 1 : 0) + (f.industry ? 1 : 0) + (f.q ? 1 : 0);

  return (
    <main className="page">
      <div className="page-head">
        <div><h1>News</h1><p>Exchange filings and market headlines as they land, tagged to companies. <span className="faint">j / k to move, enter to open, f to search.</span></p></div>
        <div className="input-wrap" style={{ width: 420, maxWidth: "100%" }}>
          <Icon name="search" size={16} />
          <input ref={searchRef} className="input" placeholder="Search headlines, companies, symbols…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "250px minmax(0, 1fr)", gap: 20, alignItems: "start" }} className="news-body">
        <aside className="card stack" style={{ position: "sticky", top: 84, gap: 18, maxHeight: "calc(100vh - 104px)", overflow: "auto" }}>
          <div className="row between"><span className="caps">Filters</span>{nActive > 0 && <button className="dot-link" onClick={() => { setF(EMPTY); setQ(""); }}><span>Reset</span></button>}</div>
          <div className="stack" style={{ gap: 6 }}>
            <button className={`chip${f.watch ? " on" : ""}`} onClick={() => setF((x) => ({ ...x, watch: !x.watch }))}>My watchlist <span className="count">{wl.length}</span></button>
            <button className={`chip${f.tagged ? " on" : ""}`} onClick={() => setF((x) => ({ ...x, tagged: !x.tagged }))}>Only company news</button>
          </div>
          <div className="stack" style={{ gap: 8 }}>
            <div className="caps">Type</div>
            <div className="chip-row">{[["filing", "Filings"], ["news", "Headlines"]].map(([k, l]) => <button key={k} className={`chip${f.kinds.includes(k) ? " on" : ""}`} onClick={() => toggle("kinds", k)}>{l}</button>)}</div>
          </div>
          <div className="stack" style={{ gap: 8 }}>
            <div className="caps">Importance</div>
            <div className="seg">{[["", "All"], ["medium", "Notable"], ["high", "Major"]].map(([k, l]) => <button key={k} className={f.materiality === k ? "on" : ""} onClick={() => setF((x) => ({ ...x, materiality: k }))}>{l}</button>)}</div>
          </div>
          {sources.length > 0 && <div className="stack" style={{ gap: 8 }}>
            <div className="caps">Source</div>
            <div className="chip-row">{sources.map((s) => <button key={s.source} className={`chip${f.sources.includes(s.source) ? " on" : ""}`} onClick={() => toggle("sources", s.source)}>{s.label}<span className="count">{s.n}</span></button>)}</div>
          </div>}
          <div className="stack" style={{ gap: 8 }}>
            <div className="caps">Category</div>
            <div className="chip-row">{CATEGORIES.map((c) => <button key={c} className={`chip${f.categories.includes(c) ? " on" : ""}`} onClick={() => toggle("categories", c)}>{titleCase(c)}</button>)}</div>
          </div>
          <div className="stack" style={{ gap: 8 }}>
            <div className="caps">Industry</div>
            <select className="input sm" value={f.industry} onChange={(e) => setF((x) => ({ ...x, industry: e.target.value }))}>
              <option value="">All industries</option>{industries.map((i) => <option key={i}>{i}</option>)}
            </select>
          </div>
        </aside>
        <section className="card flush" style={{ position: "relative" }}>
          {pending.length > 0 && (
            <button className="btn sm" style={{ position: "sticky", top: 10, left: "50%", transform: "translateX(-50%)", zIndex: 5, display: "flex", margin: "10px auto -44px" }}
              onClick={() => { setItems((x) => [...pending, ...x]); setFresh(new Set(pending.map((n) => n.news_id))); setPending([]); listRef.current?.scrollTo({ top: 0, behavior: "smooth" }); }}>
              ↑ {pending.length} new
            </button>
          )}
          <div ref={listRef} className="scroll-y" style={{ maxHeight: "calc(100vh - 210px)" }}
            onScroll={(e) => { const el = e.currentTarget; if (el.scrollTop + el.clientHeight > el.scrollHeight - 400) loadMore(); }}>
            {error && <ErrorBox error={error} />}
            {loading && <div style={{ padding: 20 }}><Loading h={400} /></div>}
            {!loading && !shown.length && !error && <div className="empty"><h3>Nothing here</h3><p className="label">{f.watch && !wl.length ? "Star some companies to build a watchlist feed." : "No items match these filters."}</p></div>}
            {!loading && <NewsFeed items={shown} onOpen={setOpen} fresh={fresh} selected={cursor >= 0 ? shown[cursor]?.news_id : open?.news_id} />}
            {!loading && more && shown.length > 0 && <div className="empty label"><span className="spinner" /></div>}
          </div>
        </section>
      </div>
      {open && <NewsSheet item={open} onClose={() => setOpen(null)} />}
      <style>{`@media (max-width: 900px) { .news-body { grid-template-columns: 1fr !important; } .news-body > aside { position: static !important; max-height: none !important; } }`}</style>
    </main>
  );
}
