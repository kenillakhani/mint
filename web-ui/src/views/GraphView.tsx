import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { EcosystemGraph, foldUnits, sides, SIDE_LABEL, topPerSide, type GraphHandle, type Impact, type Layout, type Selection } from "../components/EcosystemGraph";
import { Icon } from "../components/Icon";
import { Sheet, Star } from "../components/bits";
import { api, type GEdge, type GNode, type Graph, type ImpactRow, type SearchHit } from "../lib/api";
import { cls, cr, num, pct, titleCase } from "../lib/format";
import { useFetch, useStored } from "../lib/hooks";
import { useUniverse } from "../lib/universe";

const GROUPS = [
  { key: "up", label: "Suppliers" },
  { key: "down", label: "Customers" },
  { key: "rival", label: "Competitors" },
  { key: "ally", label: "Partners" },
  { key: "unit", label: "Show units" },
] as const;

const REL_TEXT: Record<string, string> = {
  supplies: "supplies", provides_technology: "provides technology to", provides_logistics: "provides logistics to", builds_for: "builds for",
  leases_to: "leases property to", lends_to: "lends to", distributes_for: "distributes for", competes_with: "competes with",
  substitutes: "is a substitute for", partners_with: "partners with", invests_in: "invests in", subsidiary_of: "is a unit of",
  industry_member: "classifies", joint_venture_with: "is in a JV with", affects: "affects", input_to: "is an input to",
};

export function GraphView() {
  const { id } = useParams();
  return id ? <GraphCanvas id={decodeURIComponent(id)} /> : <GraphLanding />;
}

function GraphCanvas({ id }: { id: string }) {
  const nav = useNavigate();
  const { bySymbol } = useUniverse();
  const ref = useRef<GraphHandle>(null);
  const [depth, setDepth] = useStored("mint.graph.depth", 1);
  const [layout, setLayout] = useStored<Layout>("mint.graph.layout", "ecosystem");
  const [industry, setIndustry] = useStored("mint.graph.industry", false);
  const [groups, setGroups] = useState<string[]>(GROUPS.map((g) => g.key).filter((k) => k !== "unit"));
  const [signs, setSigns] = useState<string[]>(["positive", "negative", "mixed", "unknown"]);
  const [minConf, setMinConf] = useState(0);
  const [selected, setSelected] = useState<Selection>(null);
  const [shock, setShock] = useState(0);
  const [impactRows, setImpactRows] = useState<ImpactRow[] | null>(null);
  const [showList, setShowList] = useStored("mint.graph.list", true);
  const [limit, setLimit] = useStored("mint.graph.limit", 12);

  const { data, error, loading } = useFetch((s) => api.graph(id, { depth, industry }, s), [id, depth, industry]);
  useEffect(() => { setSelected(null); setShock(0); }, [id]);
  useEffect(() => {
    if (!shock) { setImpactRows(null); return; }
    const ac = new AbortController();
    api.impact(id, shock, ac.signal).then((d) => setImpactRows(d.rows)).catch(() => setImpactRows([]));
    return () => ac.abort();
  }, [id, shock]);

  const folded = useMemo(() => (data ? (groups.includes("unit") ? data : foldUnits(data)) : null), [data, groups]);
  const limited = useMemo(() => (folded ? (limit ? topPerSide(folded, limit) : { graph: folded, hidden: 0 }) : null), [folded, limit]);
  const base = limited?.graph || null;
  const side = useMemo(() => (base ? sides(base) : new Map()), [base]);

  const view: Graph | null = useMemo(() => {
    if (!base) return null;
    const groupOk = (nid: string) => { const s = side.get(nid); return !s || s === "industry" || s === "unit" ? true : groups.includes(s); };
    const edges = base.edges.filter((e) => signs.includes(e.sign) && (e.confidence ?? 1) >= minConf && groupOk(e.source) && groupOk(e.target)
      && (e.rel_type !== "industry_member" || industry));
    const keep = new Set([base.focus]);
    edges.forEach((e) => { keep.add(e.source); keep.add(e.target); });
    return { ...base, nodes: base.nodes.filter((n) => keep.has(n.id)), edges: edges.filter((e) => keep.has(e.source) && keep.has(e.target)) };
  }, [base, side, groups, signs, minConf, industry]);

  const impact: Impact | null = useMemo(() => (impactRows ? new Map(impactRows.map((r) => [r.id, { sign: r.sign, score: r.score }])) : null), [impactRows]);
  const focusNode = data?.nodes.find((n) => n.id === data.focus);
  const focusRow = focusNode?.symbol ? bySymbol.get(focusNode.symbol) : undefined;
  const byId = useMemo(() => new Map((data?.nodes || []).map((n) => [n.id, n])), [data]);

  const toggle = (list: string[], set: (v: string[]) => void, k: string) => set(list.includes(k) ? list.filter((x) => x !== k) : [...list, k]);
  const exportPng = () => {
    const uri = ref.current?.png();
    if (!uri) return;
    const a = document.createElement("a");
    a.href = uri; a.download = `ecosystem-${focusNode?.symbol || "graph"}.png`; a.click();
  };

  return (
    <main style={{ position: "relative", height: "calc(100vh - var(--header-h) - var(--tape-h))", overflow: "hidden" }}>
      {view && view.nodes.length > 0 && (
        <EcosystemGraph ref={ref} graph={view} layout={layout} impact={impact} selected={selected} onSelect={setSelected} insetLeft={372}
          onExpand={(nid) => nav(`/graph/${encodeURIComponent(nid)}`)} />
      )}

      {/* control card */}
      <div className="card" style={{ position: "absolute", top: 16, left: 16, width: 340, padding: 18, display: "flex", flexDirection: "column", gap: 14, maxHeight: "calc(100% - 32px)", boxShadow: "var(--shadow-float)" }}>
        <div className="row" style={{ alignItems: "flex-start" }}>
          <button className="icon-btn sm" onClick={() => nav(-1)} title="Back"><Icon name="back" size={16} /></button>
          <div className="grow">
            <h3 style={{ fontSize: 20 }} className="ellipsis">{focusNode?.label || id}</h3>
            <div className="row label" style={{ gap: 8, marginTop: 2 }}>
              {focusNode?.symbol && <span className="sym">{focusNode.symbol}</span>}
              {focusRow && <><span className="num">{num(focusRow.ltp)}</span><span className={`num ${cls(focusRow.chg)}`}>{pct(focusRow.chg)}</span></>}
              {!focusNode?.symbol && focusNode && <span className="muted">{titleCase(focusNode.type)}</span>}
            </div>
          </div>
          {focusNode?.symbol && <Star symbol={focusNode.symbol} />}
        </div>
        <EntitySearch onPick={(h) => nav(`/graph/${encodeURIComponent(h.id)}`)} />
        <div className="row between">
          <div className="seg">{[1, 2].map((d) => <button key={d} className={depth === d ? "on" : ""} onClick={() => setDepth(d)}>{d === 1 ? "Direct" : "2 hops"}</button>)}</div>
          <div className="seg">{(["ecosystem", "network"] as Layout[]).map((l) => <button key={l} className={layout === l ? "on" : ""} onClick={() => setLayout(l)}>{titleCase(l)}</button>)}</div>
        </div>
        <div className="chip-row">
          {GROUPS.map((g) => <button key={g.key} className={`chip${groups.includes(g.key) ? " on" : ""}`} onClick={() => toggle(groups, setGroups, g.key)}>{g.label}</button>)}
          <button className={`chip${industry ? " on" : ""}`} onClick={() => setIndustry(!industry)}>Industry peers</button>
        </div>
        <div className="row between">
          <span className="label muted">{limited?.hidden ? `Strongest ${limit} per side · ${limited.hidden} more hidden` : "All connections"}</span>
          <div className="seg">{[[12, "Top 12"], [0, "All"]].map(([v, l]) => <button key={l} className={limit === v ? "on" : ""} onClick={() => setLimit(v as number)}>{l}</button>)}</div>
        </div>
        <div className="row between">
          <div className="chip-row">
            <button className={`chip${signs.includes("positive") ? " on" : ""}`} onClick={() => toggle(signs, setSigns, "positive")}><i style={{ width: 8, height: 8, borderRadius: 4, background: "var(--up)" }} /> Positive</button>
            <button className={`chip${signs.includes("negative") ? " on" : ""}`} onClick={() => toggle(signs, setSigns, "negative")}><i style={{ width: 8, height: 8, borderRadius: 4, background: "var(--down)" }} /> Negative</button>
          </div>
          <div className="seg" title="Minimum confidence">{[[0, "All"], [0.55, "Med+"], [0.75, "High"]].map(([v, l]) => (
            <button key={l} className={minConf === v ? "on" : ""} onClick={() => setMinConf(v as number)}>{l}</button>))}</div>
        </div>
        <div className="row between" style={{ paddingTop: 4, borderTop: "1px solid var(--hairline)" }}>
          <span className="label sym">What if it…</span>
          <div className="seg">
            <button className={shock === 0 ? "on" : ""} onClick={() => setShock(0)}>Off</button>
            <button className={shock === 1 ? "on" : ""} onClick={() => setShock(1)}>booms</button>
            <button className={shock === -1 ? "on" : ""} onClick={() => setShock(-1)}>gets hit</button>
          </div>
        </div>
        <button className="dot-link" onClick={() => setShowList(!showList)}><span>{showList ? "Hide" : "Show"} connection list</span></button>
        {showList && view && (impactRows ? <ImpactList rows={impactRows} onPick={(nid) => setSelected({ kind: "node", id: nid })} />
          : <ConnectionList graph={view} side={side} onPick={(nid) => setSelected({ kind: "node", id: nid })} />)}
      </div>

      {/* status / empty states */}
      {loading && <div className="toast" style={{ bottom: "auto", top: 24 }}><span className="spinner" /> Mapping ecosystem…</div>}
      {error && <div className="card empty" style={{ position: "absolute", top: "40%", left: "50%", transform: "translate(-50%,-50%)", width: 420 }}><h3>Couldn’t load the graph</h3><p className="label">{error}</p></div>}
      {data && !data.mapped && (
        <div className="card" style={{ position: "absolute", bottom: 16, left: "50%", transform: "translateX(-50%)", width: 520, boxShadow: "var(--shadow-float)" }}>
          <div className="row"><Icon name="sparkle" /><div className="grow">
            <div className="sym">{focusNode?.label || id}’s own ecosystem isn’t mapped yet</div>
            <div className="label muted">Showing links other companies’ maps point at it. Map it with <code>mint graph-build --symbols {focusNode?.symbol || "SYMBOL"}</code></div>
          </div></div>
        </div>
      )}

      {/* legend + zoom */}
      <div className="card label" style={{ position: "absolute", left: 372, bottom: 16, padding: "10px 16px", display: "flex", gap: 16, alignItems: "center", boxShadow: "var(--shadow-float)" }}>
        <span className="row" style={{ gap: 6 }}><i style={{ width: 18, height: 3, background: "var(--up)", borderRadius: 2 }} /> moves together</span>
        <span className="row" style={{ gap: 6 }}><i style={{ width: 18, height: 3, background: "var(--down)", borderRadius: 2 }} /> moves opposite</span>
        <span className="row" style={{ gap: 6 }}><i style={{ width: 18, height: 0, borderTop: "2px dashed var(--ink-muted)" }} /> lower confidence</span>
        <span className="row" style={{ gap: 6 }}><i style={{ width: 12, height: 12, borderRadius: 6, border: "1.5px dashed var(--ink-muted)" }} /> unlisted</span>
        <span className="row" style={{ gap: 6 }}><i style={{ width: 14, height: 10, borderRadius: 3, border: "1.5px solid var(--ink)", background: "var(--page-grey)" }} /> business unit</span>
        <span className="faint">double-click to re-centre</span>
      </div>
      <div className="row" style={{ position: "absolute", right: selected ? 600 : 16, bottom: 16, gap: 6, transition: "right .6s var(--ease-panel)" }}>
        <button className="icon-btn white" title="Zoom in" onClick={() => ref.current?.zoom(1.25)}><Icon name="plus" /></button>
        <button className="icon-btn white" title="Zoom out" onClick={() => ref.current?.zoom(0.8)}><Icon name="minus" /></button>
        <button className="icon-btn white" title="Fit" onClick={() => ref.current?.fit()}><Icon name="fit" /></button>
        <button className="icon-btn white" title="Export PNG" onClick={exportPng}><Icon name="download" /></button>
      </div>

      {selected && data && (selected.kind === "node"
        ? <NodeSheet node={byId.get(selected.id)} graph={view || data} byId={byId} onClose={() => setSelected(null)} onSelectEdge={(eid) => setSelected({ kind: "edge", id: eid })} />
        : <EdgeSheet edge={(view || data).edges.find((e) => e.id === selected.id)} byId={byId} onClose={() => setSelected(null)} onSelectNode={(nid) => setSelected({ kind: "node", id: nid })} />)}
    </main>
  );
}

function ConnectionList({ graph, side, onPick }: { graph: Graph; side: Map<string, string>; onPick: (id: string) => void }) {
  const { bySymbol } = useUniverse();
  const grouped = useMemo(() => {
    const m = new Map<string, GNode[]>();
    graph.nodes.forEach((n) => {
      if (n.id === graph.focus) return;
      const s = side.get(n.id) || "other";
      m.set(s, [...(m.get(s) || []), n]);
    });
    return ["unit", "up", "down", "rival", "ally", "industry", "other"].filter((k) => m.get(k)?.length).map((k) => [k, m.get(k)!] as const);
  }, [graph, side]);
  return (
    <div className="scroll-y" style={{ margin: "0 -18px -18px", borderTop: "1px solid var(--hairline)", minHeight: 80 }}>
      {grouped.map(([k, ns]) => (
        <div key={k}>
          <div className="caps" style={{ padding: "12px 18px 6px" }}>{SIDE_LABEL[k as keyof typeof SIDE_LABEL] || "Further out"} · {ns.length}</div>
          {ns.map((n) => {
            const r = n.symbol ? bySymbol.get(n.symbol) : undefined;
            return (
              <div key={n.id} className="row label" style={{ padding: "6px 18px", cursor: "pointer" }} onClick={() => onPick(n.id)}
                onMouseEnter={(e) => (e.currentTarget.style.background = "var(--page-grey)")} onMouseLeave={(e) => (e.currentTarget.style.background = "")}>
                <span className={n.listed ? "sym" : "muted"} style={{ minWidth: 0 }}>{n.symbol || n.label}</span>
                <span className="grow ellipsis faint">{n.symbol ? n.label : titleCase(n.type)}</span>
                {r && <span className={`num ${cls(r.chg)}`}>{pct(r.chg, 1)}</span>}
              </div>
            );
          })}
        </div>
      ))}
      {!grouped.length && <div className="empty label">No connections with these filters.</div>}
    </div>
  );
}

function ImpactList({ rows, onPick }: { rows: ImpactRow[]; onPick: (id: string) => void }) {
  const pos = rows.filter((r) => r.sign > 0), neg = rows.filter((r) => r.sign < 0);
  const block = (title: string, rs: ImpactRow[], c: string) => (
    <div>
      <div className="caps" style={{ padding: "12px 18px 6px" }}>{title} · {rs.length}</div>
      {rs.slice(0, 30).map((r) => (
        <div key={r.id} className="row label" style={{ padding: "6px 18px", cursor: "pointer" }} onClick={() => onPick(r.id)}>
          <span className="sym">{r.symbol || r.label}</span><span className="grow ellipsis faint">{r.symbol ? r.label : ""}</span>
          <span className="faint">{r.depth} hop{r.depth > 1 ? "s" : ""}</span>
          <span className="bar-cell" style={{ width: 60 }}><i style={{ width: Math.max(3, r.score * 50), background: c }} /></span>
        </div>
      ))}
    </div>
  );
  return (
    <div className="scroll-y" style={{ margin: "0 -18px -18px", borderTop: "1px solid var(--hairline)" }}>
      {block("Likely helped", pos, "var(--up)")}
      {block("Likely hurt", neg, "var(--down)")}
      {!rows.length && <div className="empty label">Nothing reachable with enough confidence.</div>}
    </div>
  );
}

function NodeSheet({ node, graph, byId, onClose, onSelectEdge }: { node?: GNode; graph: Graph; byId: Map<string, GNode>; onClose: () => void; onSelectEdge: (id: string) => void }) {
  const nav = useNavigate();
  const { bySymbol } = useUniverse();
  if (!node) return null;
  const r = node.symbol ? bySymbol.get(node.symbol) : undefined;
  const edges = graph.edges.filter((e) => e.source === node.id || e.target === node.id);
  return (
    <Sheet inline title={node.label} onClose={onClose}
      sub={<span className="row" style={{ gap: 8 }}>{node.symbol && <span className="sym">{node.symbol}</span>}<span>{node.industry || titleCase(node.type)}</span>{!node.listed && <span className="badge">Unlisted</span>}</span>}
      actions={node.symbol ? <Star symbol={node.symbol} size={18} /> : undefined}>
      {r && (
        <div className="card">
          <div className="row between" style={{ marginBottom: 6 }}>
            <div className="kpi"><span className="v num">{num(r.ltp)}</span><span className={`num label ${cls(r.chg)}`}>{pct(r.chg)} today</span></div>
            <div className="stack" style={{ gap: 2, alignItems: "flex-end" }}><span className="label muted">M Cap</span><span className="sym num">{cr(r.mcap)}</span></div>
          </div>
          <div className="stats">
            <div className="stat"><span className="k">1M</span><span className={`v ${cls(r.r1m)}`}>{pct(r.r1m, 1)}</span></div>
            <div className="stat"><span className="k">3M</span><span className={`v ${cls(r.r3m)}`}>{pct(r.r3m, 1)}</span></div>
            <div className="stat"><span className="k">P/E</span><span className="v">{num(r.pe, 1)}</span></div>
            <div className="stat"><span className="k">ROE</span><span className="v">{r.roe != null ? `${num(r.roe, 1)}%` : "–"}</span></div>
          </div>
        </div>
      )}
      <div className="row">
        {node.id !== graph.focus && <button className="btn sm" onClick={() => nav(`/graph/${encodeURIComponent(node.id)}`)}><Icon name="graph" size={16} /> Centre here</button>}
        {node.symbol && <button className="btn outline sm" onClick={() => nav(`/c/${node.symbol}`)}>Open company</button>}
      </div>
      <div className="card" style={{ padding: 0 }}>
        <div className="caps" style={{ padding: "14px 16px 6px" }}>Connections in view · {edges.length}</div>
        {edges.map((e) => <EdgeRow key={e.id} e={e} byId={byId} onClick={() => onSelectEdge(e.id)} />)}
      </div>
    </Sheet>
  );
}

function EdgeRow({ e, byId, onClick }: { e: GEdge; byId: Map<string, GNode>; onClick: () => void }) {
  const a = byId.get(e.source), b = byId.get(e.target);
  return (
    <div onClick={onClick} style={{ padding: "10px 16px", borderTop: "1px solid var(--hairline)", cursor: "pointer" }}>
      <div className="row label" style={{ gap: 6 }}>
        <i style={{ width: 8, height: 8, borderRadius: 4, flex: "none", background: e.sign === "positive" ? "var(--up)" : e.sign === "negative" ? "var(--down)" : "var(--ink-faint)" }} />
        <span className="sym">{a?.symbol || a?.label}</span><span className="muted">{REL_TEXT[e.rel_type] || e.rel_type.replace(/_/g, " ")}</span><span className="sym">{b?.symbol || b?.label}</span>
      </div>
      {e.label && e.rel_type !== "industry_member" && <div className="label muted" style={{ paddingLeft: 14 }}>{e.label}</div>}
    </div>
  );
}

function EdgeSheet({ edge, byId, onClose, onSelectNode }: { edge?: GEdge; byId: Map<string, GNode>; onClose: () => void; onSelectNode: (id: string) => void }) {
  if (!edge) return null;
  const a = byId.get(edge.source), b = byId.get(edge.target);
  const ai = edge.created_by.startsWith("ai:");
  const conf = edge.confidence >= 0.75 ? "high" : edge.confidence >= 0.55 ? "medium" : "low";
  return (
    <Sheet inline title={edge.label || titleCase(edge.rel_type)} onClose={onClose}
      sub={<span className="row" style={{ gap: 6 }}><span className="sym" style={{ cursor: "pointer" }} onClick={() => onSelectNode(edge.source)}>{a?.label}</span>
        <span>{REL_TEXT[edge.rel_type] || edge.rel_type}</span><span className="sym" style={{ cursor: "pointer" }} onClick={() => onSelectNode(edge.target)}>{b?.label}</span></span>}>
      <div className="card stack">
        <div className="row" style={{ gap: 8 }}>
          <span className={`badge ${edge.sign === "positive" ? "up" : edge.sign === "negative" ? "dn" : ""}`}>{edge.sign === "positive" ? "Moves together" : edge.sign === "negative" ? "Moves opposite" : titleCase(edge.sign)}</span>
          <span className="badge">{edge.strength >= 0.8 ? "Core" : edge.strength >= 0.5 ? "Significant" : "Minor"} link</span>
        </div>
        {edge.rationale && <p style={{ margin: 0 }}>{edge.rationale}</p>}
      </div>
      <div className="label muted" style={{ padding: "0 4px" }}>
        {ai ? `AI-mapped, ${conf} confidence${edge.corroboration > 1 ? `, found independently in ${edge.corroboration} company maps` : ""}. Verify before acting on it.` : "From exchange classification."}
      </div>
    </Sheet>
  );
}

function EntitySearch({ onPick }: { onPick: (h: SearchHit) => void }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  useEffect(() => {
    if (q.trim().length < 2) { setHits([]); return; }
    const ac = new AbortController();
    const t = setTimeout(() => api.search(q.trim(), ac.signal).then((d) => setHits(d.hits.slice(0, 8))).catch(() => {}), 100);
    return () => { clearTimeout(t); ac.abort(); };
  }, [q]);
  return (
    <div style={{ position: "relative" }}>
      <div className="input-wrap"><Icon name="search" size={16} /><input className="input sm" placeholder="Jump to company, brand, unit…" value={q} onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && hits[0]) { onPick(hits[0]); setQ(""); } }} /></div>
      {hits.length > 0 && (
        <div className="popover" style={{ top: 42, left: 0, right: 0, padding: 6 }}>
          {hits.map((h) => (
            <div key={h.id} className="palette-item" style={{ gridTemplateColumns: "1fr auto", padding: "6px 10px" }} onClick={() => { onPick(h); setQ(""); }}
              onMouseEnter={(e) => e.currentTarget.classList.add("on")} onMouseLeave={(e) => e.currentTarget.classList.remove("on")}>
              <div className="ellipsis"><span className="sym">{h.symbol || h.label}</span> <span className="label muted">{h.symbol ? h.label : titleCase(h.type)}</span></div>
              {h.match && <span className="label faint">“{h.match}”</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function GraphLanding() {
  const nav = useNavigate();
  const { rows } = useUniverse();
  const mapped = useMemo(() => rows.filter((r) => r.links > 0).sort((a, b) => b.links - a.links), [rows]);
  return (
    <main className="page" style={{ maxWidth: 1100, margin: "0 auto", paddingTop: 60 }}>
      <h1 style={{ fontSize: 54 }}>Who moves when they move?</h1>
      <p className="muted" style={{ fontSize: 16, maxWidth: 620, margin: "12px 0 28px" }}>
        Open any company to see its suppliers, customers, landlords, lenders, partners and rivals on one canvas, then run
        “what if it booms / gets hit” to see who else is exposed.
      </p>
      <div style={{ maxWidth: 560 }}><EntitySearch onPick={(h) => nav(`/graph/${encodeURIComponent(h.id)}`)} /></div>
      <div className="caps" style={{ margin: "36px 0 12px" }}>Mapped ecosystems · {mapped.length}</div>
      <div className="chip-row">
        {mapped.slice(0, 80).map((r) => (
          <button key={r.symbol} className="chip white" onClick={() => nav(`/graph/NSE:${r.symbol}`)}>
            <b>{r.symbol}</b><span className="count">{r.links}</span>
          </button>
        ))}
        {!mapped.length && <p className="muted">No ecosystems mapped yet. Run <code>mint graph-build --index "NIFTY 100"</code>.</p>}
      </div>
    </main>
  );
}
