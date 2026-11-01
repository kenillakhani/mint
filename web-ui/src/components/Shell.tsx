import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { NavLink, useNavigate } from "react-router-dom";
import { api, type IndexQuote, type SearchHit } from "../lib/api";
import { cls, hhmm, num, pct } from "../lib/format";
import { useFetch, useHotkey, useLiveEvents, useLiveState } from "../lib/hooks";
import { useUniverse } from "../lib/universe";
import { Icon } from "./Icon";

const NAV = [
  { to: "/", label: "Markets", key: "1" },
  { to: "/screener", label: "Screener", key: "2" },
  { to: "/graph", label: "Graph", key: "3" },
  { to: "/news", label: "News", key: "4" },
  { to: "/watchlist", label: "Watchlist", key: "5" },
];

export function Shell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [stuck, setStuck] = useState(false);
  const nav = useNavigate();
  useHotkey("k", (e) => { e.preventDefault(); setOpen(true); }, { meta: true, allowInInput: true });
  useHotkey("/", (e) => { e.preventDefault(); setOpen(true); });
  NAV.forEach((n) => useHotkey(n.key, () => nav(n.to))); // eslint-disable-line react-hooks/rules-of-hooks
  useEffect(() => {
    const f = () => setStuck(window.scrollY > 4);
    window.addEventListener("scroll", f, { passive: true });
    return () => window.removeEventListener("scroll", f);
  }, []);

  return (
    <div className="app">
      <header className={`header${stuck ? " stuck" : ""}`}>
        <NavLink to="/" className="brand"><span className="brand-dot" />mint <small>terminal</small></NavLink>
        <nav className="nav">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"} className={({ isActive }) => (isActive ? "active" : "")}>
              {n.label}<kbd>{n.key}</kbd>
            </NavLink>
          ))}
          <a href="/lab" title="Backtests, hypotheses and portfolio research">Lab</a>
        </nav>
        <div className="header-right">
          <LiveBadge />
          <button className="search-trigger" onClick={() => setOpen(true)}>
            <Icon name="search" /> <span className="hide-sm">Search company, brand, sector…</span>
            <span className="kbd">⌘K</span>
          </button>
        </div>
      </header>
      <Tape />
      {children}
      {open && <Palette onClose={() => setOpen(false)} />}
    </div>
  );
}

function LiveBadge() {
  const live = useLiveState();
  const { quotesAt } = useUniverse();
  const at = live.quotesAt || quotesAt;
  const label = !live.connected ? "Offline" : live.marketOpen === false ? "Market closed" : "Live";
  return (
    <span className="live" title={at ? `Quotes as of ${new Date(at).toLocaleString("en-IN")}` : "Waiting for quotes"}>
      <i className={`live-dot${live.connected ? " on" : ""}`} />
      <span>{label}{at ? ` · ${hhmm(at)}` : ""}</span>
    </span>
  );
}

function Tape() {
  const nav = useNavigate();
  const { rows } = useUniverse();
  const { data, reload } = useFetch((s) => api.market(s), []);
  useLiveEvents((e) => { if (e.type === "indices") reload(); });
  const items = useMemo(() => {
    const idx: { k: string; label: string; v: number | null; c: number | null; to?: string }[] = (data?.indices || [])
      .slice(0, 12).map((i: IndexQuote) => ({ k: i.name, label: i.name, v: i.last, c: i.pct_change }));
    const movers = rows.filter((r) => r.chg != null && r.mcap != null && r.mcap > 2e11)
      .sort((a, b) => Math.abs(b.chg!) - Math.abs(a.chg!)).slice(0, 18)
      .map((r) => ({ k: r.symbol, label: r.symbol, v: r.ltp, c: r.chg, to: `/c/${r.symbol}` }));
    return [...idx, ...movers];
  }, [data, rows]);
  if (!items.length) return <div className="tape" />;
  const loop = [...items, ...items];
  return (
    <div className="tape" aria-label="Ticker tape">
      <div className="tape-track">
        {loop.map((it, i) => (
          <span key={i} className="row" style={{ gap: 34 }}>
            <span className="tape-item" onClick={() => it.to && nav(it.to)}>
              <b>{it.label}</b><span className="num">{num(it.v)}</span><span className={`num ${cls(it.c)}`}>{pct(it.c)}</span>
            </span>
            <i className="tape-sep" />
          </span>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- command palette
type Item = { key: string; group: string; icon: string; title: string; sub?: string; right?: ReactNode; go: (alt: boolean) => void };

const PAGES: { title: string; to: string; words: string }[] = [
  { title: "Markets", to: "/", words: "home markets overview heatmap movers" },
  { title: "Screener", to: "/screener", words: "screener filter scan table" },
  { title: "Graph", to: "/graph", words: "graph ecosystem network supply chain" },
  { title: "News", to: "/news", words: "news filings announcements feed" },
  { title: "Watchlist", to: "/watchlist", words: "watchlist favourites stars" },
];

function Palette({ onClose }: { onClose: () => void }) {
  const nav = useNavigate();
  const { rows } = useUniverse();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [sel, setSel] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const t = q.trim();
    if (t.length < 2) { setHits([]); return; }
    const ac = new AbortController();
    const h = setTimeout(() => api.search(t, ac.signal).then((d) => setHits(d.hits)).catch(() => {}), 90);
    return () => { clearTimeout(h); ac.abort(); };
  }, [q]);

  const items: Item[] = useMemo(() => {
    const t = q.trim().toUpperCase();
    const out: Item[] = [];
    const go = (to: string) => () => { nav(to); onClose(); };
    if (t) {
      const exact = rows.filter((r) => r.symbol.startsWith(t) || r.name.toUpperCase().includes(t))
        .sort((a, b) => (a.symbol === t ? -1 : b.symbol === t ? 1 : 0) || (b.mcap || 0) - (a.mcap || 0)).slice(0, 8);
      const seen = new Set(exact.map((r) => `NSE:${r.symbol}`));
      exact.forEach((r) => out.push({
        key: r.symbol, group: "Companies", icon: r.symbol.slice(0, 2), title: r.symbol, sub: r.name,
        right: <span className={`num label ${cls(r.chg)}`}>{num(r.ltp)} · {pct(r.chg)}</span>,
        go: (alt) => { nav(alt ? `/graph/NSE:${r.symbol}` : `/c/${r.symbol}`); onClose(); },
      }));
      hits.filter((h) => !seen.has(h.id)).slice(0, 8).forEach((h) => out.push({
        key: h.id, group: h.type === "company" ? "Companies" : "Ecosystem", icon: h.type === "company" ? (h.symbol || "").slice(0, 2) : "◇",
        title: h.symbol || h.label, sub: h.symbol ? `${h.label}${h.match ? ` · “${h.match}”` : ""}` : `${h.type.replace(/_/g, " ")}${h.match ? ` · “${h.match}”` : ""}`,
        go: (alt) => { nav(h.symbol && !alt ? `/c/${h.symbol}` : `/graph/${encodeURIComponent(h.id)}`); onClose(); },
      }));
    }
    PAGES.filter((p) => !t || p.words.toUpperCase().includes(t) || p.title.toUpperCase().startsWith(t))
      .forEach((p) => out.push({ key: p.to, group: "Go to", icon: "→", title: p.title, go: go(p.to) }));
    return out;
  }, [q, rows, hits, nav, onClose]);

  useEffect(() => setSel(0), [q]);
  useEffect(() => { listRef.current?.querySelector(".on")?.scrollIntoView({ block: "nearest" }); }, [sel]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") onClose();
    else if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(s + 1, items.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
    else if (e.key === "Enter") { e.preventDefault(); items[sel]?.go(e.shiftKey); }
  };

  let lastGroup = "";
  return (
    <>
      <div className="scrim" onClick={onClose} />
      <div className="palette" role="dialog" aria-label="Search">
        <input autoFocus className="input" placeholder="Symbol, company, brand (try “jio”), sector or page…" value={q}
          onChange={(e) => setQ(e.target.value)} onKeyDown={onKey} />
        <div className="palette-list" ref={listRef}>
          {items.map((it, i) => {
            const head = it.group !== lastGroup ? (lastGroup = it.group) : null;
            return (
              <div key={it.key + i}>
                {head && <div className="palette-group caps">{head}</div>}
                <div className={`palette-item${i === sel ? " on" : ""}`} onMouseEnter={() => setSel(i)} onClick={(e) => it.go(e.shiftKey)}>
                  <span className="ico">{it.icon}</span>
                  <div className="grow"><div className="sym">{it.title}</div>{it.sub && <div className="label muted ellipsis">{it.sub}</div>}</div>
                  {it.right}
                </div>
              </div>
            );
          })}
          {!items.length && <div className="empty">No match. Try a symbol, a company name or a brand.</div>}
        </div>
        <div className="palette-foot"><span>↵ open</span><span>⇧↵ ecosystem graph</span><span>↑↓ move</span><span>esc close</span></div>
      </div>
    </>
  );
}
