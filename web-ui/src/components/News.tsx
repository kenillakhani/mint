import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, type GEdge, type GNode, type NewsItem } from "../lib/api";
import { ago, cls, dayKey, hhmm, pct, titleCase } from "../lib/format";
import { useUniverse } from "../lib/universe";
import { Icon } from "./Icon";
import { Sheet, TickerChip } from "./bits";

const HOT = new Set(["financial_results", "order_win", "acquisition_or_merger", "capital_raise"]);

export function NewsRow({ item, onOpen, fresh, compact, selected }: { item: NewsItem; onOpen: (n: NewsItem) => void; fresh?: boolean; compact?: boolean; selected?: boolean }) {
  return (
    <div className={fresh ? "flash" : ""} onClick={() => onOpen(item)} data-news={item.news_id}
      style={{ display: "grid", gridTemplateColumns: compact ? "44px 1fr" : "52px 110px 1fr auto", gap: 12, padding: compact ? "10px 0" : "11px 18px",
        borderBottom: "1px solid var(--hairline)", cursor: "pointer", background: selected ? "#eef0f4" : undefined, alignItems: "baseline" }}
      onMouseEnter={(e) => !selected && (e.currentTarget.style.background = "#f7f7f9")} onMouseLeave={(e) => !selected && (e.currentTarget.style.background = "")}>
      <span className="num label muted">{hhmm(item.published_at)}</span>
      {!compact && <span className="label ellipsis" title={item.source_label}>
        <span className={`badge${item.kind === "filing" ? " ink" : ""}`}>{item.kind === "filing" ? "NSE filing" : item.source_label}</span></span>}
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: compact ? 13 : 14, lineHeight: 1.4, fontWeight: item.materiality === "high" ? 600 : 400 }}>
          {item.materiality === "high" && HOT.has(item.category || "") && <span className="brand-dot" style={{ display: "inline-block", width: 6, height: 6, marginRight: 6, verticalAlign: 2 }} />}
          {item.title}
        </div>
        {(item.symbols.length > 0 || compact) && (
          <div className="row wrap" style={{ gap: 4, marginTop: 5 }}>
            {item.symbols.slice(0, 5).map((s) => <TickerChip key={s} symbol={s} />)}
            {compact && <span className="micro faint">{item.kind === "filing" ? "NSE filing" : item.source_label} · {ago(item.published_at)}</span>}
          </div>
        )}
      </div>
      {!compact && <span className="label faint" style={{ whiteSpace: "nowrap" }}>{item.category && !["other", "general", "routine"].includes(item.category) ? (item.category === "ipo" ? "IPO" : titleCase(item.category)) : ""}</span>}
    </div>
  );
}

export function NewsFeed({ items, onOpen, fresh, compact, grouped = true, selected }: {
  items: NewsItem[]; onOpen: (n: NewsItem) => void; fresh?: Set<string>; compact?: boolean; grouped?: boolean; selected?: string | null;
}) {
  let last = "";
  return (
    <div>
      {items.map((n) => {
        const d = dayKey(n.published_at);
        const head = grouped && d !== last ? (last = d) : null;
        return (
          <div key={n.news_id}>
            {head && <div className="caps" style={{ padding: compact ? "14px 0 6px" : "16px 18px 6px", background: compact ? undefined : "var(--paper)", position: compact ? undefined : "sticky", top: 0, zIndex: 1 }}>{head}</div>}
            <NewsRow item={n} onOpen={onOpen} fresh={fresh?.has(n.news_id)} compact={compact} selected={selected === n.news_id} />
          </div>
        );
      })}
    </div>
  );
}

type Ripple = { node: GNode; edge: GEdge; via: string };

/** Detail sheet: the item, the companies it names, and who those companies are connected to. */
export function NewsSheet({ item, onClose }: { item: NewsItem; onClose: () => void }) {
  const nav = useNavigate();
  const { bySymbol } = useUniverse();
  const [ripple, setRipple] = useState<Ripple[] | null>(null);

  useEffect(() => {
    setRipple(null);
    if (!item.symbols.length) { setRipple([]); return; }
    const ac = new AbortController();
    Promise.all(item.symbols.slice(0, 3).map((s) => api.graph(`NSE:${s}`, { depth: 1 }, ac.signal).catch(() => null))).then((gs) => {
      const out: Ripple[] = [];
      const seen = new Set(item.symbols.map((s) => `NSE:${s}`));
      gs.forEach((g, i) => {
        if (!g) return;
        const nodes = new Map(g.nodes.map((n) => [n.id, n]));
        g.edges.filter((e) => e.rel_type !== "industry_member" && e.rel_type !== "subsidiary_of")
          .sort((a, b) => b.strength * b.confidence - a.strength * a.confidence).forEach((e) => {
          const other = e.source === g.focus ? e.target : e.target === g.focus ? e.source : null;
          if (!other || seen.has(other)) return;
          const n = nodes.get(other);
          if (!n) return;
          seen.add(other);
          out.push({ node: n, edge: e, via: item.symbols[i] });
        });
      });
      // tradable companies first, strongest links first within each group
      setRipple([...out.filter((r) => r.node.listed), ...out.filter((r) => !r.node.listed)].slice(0, 24));
    });
    return () => ac.abort();
  }, [item]);

  return (
    <Sheet title={item.title} onClose={onClose}
      sub={<span>{item.kind === "filing" ? "NSE filing" : item.source_label} · {item.published_at ? new Date(item.published_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" }) : "undated"}{item.category && item.category !== "other" ? ` · ${titleCase(item.category)}` : ""}</span>}>
      {(item.summary || item.url) && (
        <div className="card stack">
          {item.summary && <p style={{ margin: 0, color: "var(--ink-soft)" }}>{item.summary}</p>}
          {item.url && <a className="dot-link" href={item.url} target="_blank" rel="noreferrer"><span>{item.kind === "filing" ? "Open filing" : "Read at source"}</span> <Icon name="external" size={13} /></a>}
        </div>
      )}
      {item.symbols.length > 0 && (
        <div className="card" style={{ padding: 0 }}>
          <div className="caps" style={{ padding: "14px 16px 6px" }}>Companies in this story</div>
          {item.symbols.map((s) => {
            const r = bySymbol.get(s);
            return (
              <div key={s} className="row" style={{ padding: "10px 16px", borderTop: "1px solid var(--hairline)", cursor: "pointer" }} onClick={() => nav(`/c/${s}`)}>
                <span className="sym">{s}</span><span className="grow ellipsis label muted">{r?.name}</span>
                {r && <span className={`num label ${cls(r.chg)}`}>{pct(r.chg)}</span>}
                <button className="icon-btn sm" title="Ecosystem graph" onClick={(e) => { e.stopPropagation(); nav(`/graph/NSE:${s}`); }}><Icon name="graph" size={15} /></button>
              </div>
            );
          })}
        </div>
      )}
      {item.symbols.length > 0 && (
        <div className="card" style={{ padding: 0 }}>
          <div className="row between" style={{ padding: "14px 16px 6px" }}><span className="caps">Ripple: who else this touches</span></div>
          {ripple === null && <div style={{ padding: 16 }}><div className="skeleton" style={{ height: 80 }} /></div>}
          {ripple?.length === 0 && <div className="label muted" style={{ padding: "4px 16px 16px" }}>No mapped connections for these companies yet.</div>}
          {ripple?.map((r) => {
            const q = r.node.symbol ? bySymbol.get(r.node.symbol) : undefined;
            return (
              <div key={r.node.id} className="row label" style={{ padding: "8px 16px", borderTop: "1px solid var(--hairline)", cursor: r.node.symbol ? "pointer" : "default" }}
                onClick={() => r.node.symbol && nav(`/c/${r.node.symbol}`)}>
                <i style={{ width: 8, height: 8, borderRadius: 4, flex: "none", background: r.edge.sign === "positive" ? "var(--up)" : r.edge.sign === "negative" ? "var(--down)" : "var(--ink-faint)" }} />
                <span className={r.node.listed ? "sym" : ""}>{r.node.symbol || r.node.label}</span>
                <span className="grow ellipsis faint">{r.edge.label} · via {r.via}</span>
                {q && <span className={`num ${cls(q.chg)}`}>{pct(q.chg, 1)}</span>}
              </div>
            );
          })}
        </div>
      )}
    </Sheet>
  );
}
