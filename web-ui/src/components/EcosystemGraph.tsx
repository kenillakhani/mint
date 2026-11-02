import cytoscape, { type Core, type ElementDefinition, type EventObject } from "cytoscape";
import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type Simulation, type SimulationLinkDatum, type SimulationNodeDatum } from "d3-force";
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import type { GEdge, GNode, Graph } from "../lib/api";
import { isNum } from "../lib/format";

type SimNode = SimulationNodeDatum & { id: string; r: number; tx?: number; ty?: number; phase: number; amp: number; speed: number };
type SimLink = SimulationLinkDatum<SimNode> & { focusEdge: boolean; s: number };
const reducedMotion = () => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

export type Selection = { kind: "node"; id: string } | { kind: "edge"; id: string } | null;
export type GraphHandle = { fit: () => void; png: () => string | undefined; zoom: (f: number) => void };
export type Layout = "ecosystem" | "network";
export type Impact = Map<string, { sign: number; score: number }>;

// Which side of the focus a neighbour sits on, from the focus's point of view.
type Side = "up" | "down" | "rival" | "ally" | "unit" | "industry";
const UPSTREAM = new Set(["supplies", "provides_technology", "provides_logistics", "builds_for", "leases_to", "lends_to"]);
const RIVAL = new Set(["competes_with", "substitutes"]);
const ALLY = new Set(["partners_with", "invests_in", "joint_venture_with"]);

export const SIDE_LABEL: Record<Side, string> = {
  up: "Suppliers & vendors", down: "Customers & channels", rival: "Competitors & substitutes", ally: "Partners & owners", unit: "Business units", industry: "Industry",
};

/** Classify each node by its strongest relation to the focus cluster (focus + its business units). */
export function sides(g: Graph): Map<string, Side> {
  const core = new Set([g.focus]);
  g.edges.forEach((e) => { if (e.rel_type === "subsidiary_of" && e.target === g.focus) core.add(e.source); });
  const out = new Map<string, Side>();
  const rank: Record<Side, number> = { unit: 6, rival: 5, up: 4, down: 3, ally: 2, industry: 1 };
  const put = (id: string, s: Side) => { const cur = out.get(id); if (!cur || rank[s] > rank[cur]) out.set(id, s); };
  core.forEach((id) => id !== g.focus && put(id, "unit"));
  for (const e of g.edges) {
    const sIn = core.has(e.source), tIn = core.has(e.target);
    if (sIn === tIn) continue;
    const other = sIn ? e.target : e.source;
    if (e.rel_type === "industry_member") put(other, "industry");
    else if (RIVAL.has(e.rel_type)) put(other, "rival");
    else if (ALLY.has(e.rel_type)) put(other, "ally");
    else if (e.rel_type === "distributes_for") put(other, "down");
    else if (UPSTREAM.has(e.rel_type)) put(other, tIn ? "up" : "down");
    else put(other, "ally");
  }
  return out;
}

/** Fold the focus's business units into the focus: their edges re-attach to the parent, labelled with the unit
 *  ("Jio Platforms · tower colocation"), duplicates keep the strongest link. Keeps the map readable for conglomerates. */
export function foldUnits(g: Graph): Graph {
  // units of the focus fold into the focus; units of other companies fold into their listed parent
  const target = new Map<string, { id: string; unit: string }>();
  const nodes = new Map(g.nodes.map((n) => [n.id, n]));
  g.edges.forEach((e) => {
    if (e.rel_type === "subsidiary_of" && e.target === g.focus) target.set(e.source, { id: g.focus, unit: nodes.get(e.source)?.label || e.source });
  });
  g.nodes.forEach((n) => {
    if (n.type === "business_unit" && !target.has(n.id) && n.parent && n.parent.id !== n.id) {
      target.set(n.id, { id: n.parent.id, unit: n.label });
      if (!nodes.has(n.parent.id)) nodes.set(n.parent.id, { ...n.parent, depth: n.depth });
    }
  });
  if (!target.size) return g;
  const short = (s: string) => s.replace(/\b(Limited|Ltd\.?|Private|Pvt\.?)\b/gi, "").trim();
  const best = new Map<string, GEdge>();
  for (const e of g.edges) {
    const st = target.get(e.source), tt = target.get(e.target);
    if (e.rel_type === "subsidiary_of" && st && st.id === e.target) continue;
    const src = st ? st.id : e.source, tgt = tt ? tt.id : e.target;
    if (src === tgt) continue;
    const unit = (st || tt)?.unit;
    const ne: GEdge = unit ? { ...e, source: src, target: tgt, label: `${short(unit)} · ${e.label}` } : e;
    const k = [src, tgt].sort().join("|") + "|" + e.rel_type;
    const cur = best.get(k);
    if (!cur || ne.strength * ne.confidence > cur.strength * cur.confidence) best.set(k, ne);
  }
  return { ...g, nodes: [...nodes.values()].filter((n) => !target.has(n.id)), edges: [...best.values()] };
}

type Arc = Exclude<Side, "unit">;
const ARC_ORDER: Arc[] = ["down", "rival", "up", "ally", "industry"];

/** Angular arcs (degrees) per side, proportional to how many neighbours each side has, in a fixed order around the
 *  focus: customers right, competitors below, suppliers left, partners above. */
export function sectorArcs(counts: Map<Side, number>): Partial<Record<Arc, [number, number]>> {
  const present = ARC_ORDER.filter((s) => (counts.get(s) || 0) > 0);
  if (!present.length) return {};
  const gap = 10, avail = 360 - gap * present.length;
  const total = present.reduce((a, s) => a + (counts.get(s) || 0), 0);
  const raw = present.map((s) => Math.max(34, (avail * (counts.get(s) || 0)) / total));
  const k = avail / raw.reduce((a, b) => a + b, 0);
  const spans = raw.map((x) => x * k);
  const out: Partial<Record<Arc, [number, number]>> = {};
  let a = -spans[0] / 2;
  present.forEach((s, i) => { out[s] = [a, a + spans[i]]; a += spans[i] + gap; });
  return out;
}

const STRETCH = 1.45; // canvases are wide: spread the rings into an ellipse

function focusScores(g: Graph): Map<string, number> {
  const sc = new Map<string, number>();
  g.edges.forEach((e) => {
    const v = (e.strength || 0.5) * (e.confidence || 0.5);
    [e.source, e.target].forEach((id) => sc.set(id, Math.max(sc.get(id) || 0, v)));
  });
  return sc;
}

/** Keep the `n` strongest direct neighbours per side (and anything hanging off them); returns the hidden count. */
export function topPerSide(g: Graph, n: number): { graph: Graph; hidden: number } {
  const side = sides(g);
  const sc = focusScores(g);
  const bySide = new Map<string, string[]>();
  g.nodes.forEach((x) => {
    if (x.id === g.focus || x.depth !== 1) return;
    const s = side.get(x.id) || "other";
    bySide.set(s, [...(bySide.get(s) || []), x.id]);
  });
  const keep = new Set<string>([g.focus]);
  let hidden = 0;
  bySide.forEach((ids, s) => {
    const sorted = ids.sort((a, b) => (sc.get(b) || 0) - (sc.get(a) || 0));
    const cap = s === "unit" ? Infinity : n;
    sorted.forEach((id, i) => (i < cap ? keep.add(id) : hidden++));
  });
  g.nodes.forEach((x) => { if (x.depth === 0) keep.add(x.id); });
  g.nodes.filter((x) => x.depth >= 2).forEach((x) => {
    if (g.edges.some((e) => (e.source === x.id && keep.has(e.target)) || (e.target === x.id && keep.has(e.source)))) keep.add(x.id);
  });
  return { graph: { ...g, nodes: g.nodes.filter((x) => keep.has(x.id)), edges: g.edges.filter((e) => keep.has(e.source) && keep.has(e.target)) }, hidden };
}

function ecosystemPositions(g: Graph): Map<string, { x: number; y: number }> {
  const pos = new Map<string, { x: number; y: number }>();
  pos.set(g.focus, { x: 0, y: 0 });
  const side = sides(g);
  const byNode = new Map(g.nodes.map((n) => [n.id, n]));
  const sc = focusScores(g);
  const groups = new Map<Side, string[]>();
  side.forEach((s, id) => { if (byNode.has(id)) groups.set(s, [...(groups.get(s) || []), id]); });

  const units = (groups.get("unit") || []).sort();
  const unitR = Math.max(150, units.length * 24);
  units.forEach((id, i) => {
    const a = (-90 + (360 / Math.max(units.length, 1)) * i) * (Math.PI / 180);
    pos.set(id, { x: Math.cos(a) * unitR, y: Math.sin(a) * unitR });
  });
  const outer = units.length ? unitR + 230 : 330;
  const counts = new Map<Side, number>();
  groups.forEach((ids, s) => counts.set(s, ids.length));
  const arcs = sectorArcs(counts);

  (Object.keys(arcs) as Arc[]).forEach((s) => {
    const ids = (groups.get(s) || []).sort((a, b) => (sc.get(b) || 0) - (sc.get(a) || 0)); // strongest links innermost
    const [a0, a1] = arcs[s]!;
    let placed = 0, ring = 0;
    while (placed < ids.length) {
      const r = outer + ring * 125;
      const cap = Math.max(2, Math.floor(((a1 - a0) * Math.PI / 180) * r * 1.15 / 92));
      const chunk = ids.slice(placed, placed + cap);
      chunk.forEach((id, k) => {
        const t = chunk.length === 1 ? 0.5 : (k + 0.5) / chunk.length;
        const a = (a0 + (a1 - a0) * t) * (Math.PI / 180);
        pos.set(id, { x: Math.cos(a) * r * STRETCH, y: Math.sin(a) * r });
      });
      placed += chunk.length;
      ring++;
    }
  });

  // depth-2 (and anything unplaced) fans out beyond its first placed neighbour
  const placedNeighbour = (id: string) => {
    for (const e of g.edges) {
      if (e.source === id && pos.has(e.target)) return e.target;
      if (e.target === id && pos.has(e.source)) return e.source;
    }
    return null;
  };
  const fan = new Map<string, number>();
  g.nodes.filter((n) => !pos.has(n.id)).sort((a, b) => a.depth - b.depth).forEach((n) => {
    const p = placedNeighbour(n.id);
    const base = p ? pos.get(p)! : { x: 0, y: 0 };
    const k = fan.get(p || "") || 0;
    fan.set(p || "", k + 1);
    const ang = Math.atan2(base.y, base.x) + (k % 2 ? 1 : -1) * Math.ceil(k / 2) * 0.16;
    const r = Math.hypot(base.x, base.y) + 190 + (k % 3) * 30;
    pos.set(n.id, { x: Math.cos(ang) * r, y: Math.sin(ang) * r });
  });
  return pos;
}

const tint = (chg: number | null | undefined) => {
  if (!isNum(chg) || chg === 0) return "#ffffff";
  const a = Math.min(Math.abs(chg) / 4, 1);
  const mix = (c: number[]) => `rgb(${c.map((v) => Math.round(255 - (255 - v) * (0.12 + a * 0.38))).join(",")})`;
  return chg > 0 ? mix([29, 156, 30]) : mix([201, 12, 44]);
};

function nodeSize(n: GNode, focus: string) {
  if (n.id === focus) return 86;
  if (isNum(n.mcap) && n.mcap > 0) return Math.max(34, Math.min(70, 16 + Math.log10(n.mcap / 1e9) * 14));
  return n.type === "business_unit" ? 46 : 30;
}

function elements(g: Graph, impact: Impact | null, layout: Layout): ElementDefinition[] {
  const pos = layout === "ecosystem" ? ecosystemPositions(g) : null;
  const nodes: ElementDefinition[] = g.nodes.map((n) => {
    const im = impact?.get(n.id);
    const fill = impact ? (n.id === g.focus ? "#000" : im ? (im.sign > 0 ? "#d7f0d7" : im.sign < 0 ? "#f8d5dc" : "#eee") : "#fff") : tint(n.chg);
    return {
      group: "nodes",
      data: {
        id: n.id, label: n.symbol || n.label, full: n.label, size: nodeSize(n, g.focus), fill,
        ring: impact && im ? (im.sign > 0 ? "#1d9c1e" : im.sign < 0 ? "#c90c2c" : "#999") : "#cfcfd4",
      },
      classes: [n.id === g.focus ? "focus" : "", n.type, n.listed ? "listed" : "unlisted", impact && !im && n.id !== g.focus ? "dim" : ""].join(" "),
      position: pos?.get(n.id),
    };
  });
  const edges: ElementDefinition[] = g.edges.map((e: GEdge) => ({
    group: "edges",
    data: { id: e.id, source: e.source, target: e.target, label: e.label, w: 1 + (e.strength || 0.5) * 3.2 },
    classes: [`sign-${e.sign}`, e.confidence < 0.5 ? "weak" : "", layout === "ecosystem" && e.source !== g.focus && e.target !== g.focus ? "peer" : "", RIVAL.has(e.rel_type) || ALLY.has(e.rel_type) ? "sym" : "dir", e.rel_type === "industry_member" ? "industry-edge" : "", e.rel_type === "subsidiary_of" ? "unit-edge" : ""].join(" "),
  }));
  return [...nodes, ...edges];
}

const STYLE: cytoscape.StylesheetStyle[] = [
  { selector: "node", style: {
    width: "data(size)", height: "data(size)", "background-color": "data(fill)", "border-width": 1.5, "border-color": "data(ring)",
    label: "data(label)", "font-family": "Bricolage Grotesque, system-ui", "font-size": 12, "font-weight": 600, color: "#000",
    "text-valign": "bottom", "text-margin-y": 6, "text-background-color": "#f2f2f4", "text-background-opacity": 0.85,
    "text-background-padding": "2px", "text-background-shape": "roundrectangle", "transition-property": "opacity, border-width", "transition-duration": 200,
    "min-zoomed-font-size": 7,
  } as any },
  { selector: "node.unlisted", style: { "border-style": "dashed", "font-weight": 400, color: "#202020", "text-wrap": "ellipsis", "text-max-width": "110px" } as any },
  { selector: "node.business_unit", style: { shape: "round-rectangle", "background-color": "#f2f2f4", "border-color": "#000", "border-style": "solid", "font-weight": 600 } as any },
  { selector: "node.industry, node.segment", style: { shape: "round-tag", "background-color": "#e6e6e9", "border-width": 0, "font-weight": 400 } as any },
  { selector: "node.focus", style: {
    "background-color": "#000", "border-color": "#000", color: "#fff", "text-valign": "center", "text-margin-y": 0, "font-size": 14,
    "font-family": "Quicksand, system-ui", "font-weight": 700, "text-background-opacity": 0,
  } as any },
  { selector: "node.sector", style: {
    width: 1, height: 1, "background-opacity": 0, "border-width": 0, label: "data(label)", color: "rgba(0,0,0,.45)", "font-size": 10,
    "font-weight": 600, "text-valign": "center", "text-background-opacity": 0, events: "no",
  } as any },
  { selector: "node:selected", style: { "border-width": 3.5, "border-color": "#000" } as any },
  { selector: "node.dim", style: { opacity: 0.25 } as any },
  { selector: "edge", style: {
    width: "data(w)", "curve-style": "bezier", "line-color": "rgba(0,0,0,.22)", "target-arrow-color": "rgba(0,0,0,.22)",
    "arrow-scale": 0.8, opacity: 0.9, "transition-property": "opacity", "transition-duration": 200,
  } as any },
  { selector: "edge.dir", style: { "target-arrow-shape": "triangle" } as any },
  { selector: "edge.sign-positive", style: { "line-color": "rgba(29,156,30,.55)", "target-arrow-color": "rgba(29,156,30,.7)" } as any },
  { selector: "edge.sign-negative", style: { "line-color": "rgba(201,12,44,.6)", "target-arrow-color": "rgba(201,12,44,.7)" } as any },
  { selector: "edge.sign-mixed", style: { "line-color": "rgba(0,0,0,.35)", "line-style": "dashed", "line-dash-pattern": [2, 3] } as any },
  { selector: "edge.weak", style: { "line-style": "dashed", "line-dash-pattern": [6, 4] } as any },
  { selector: "edge.industry-edge", style: { "line-color": "rgba(0,0,0,.1)", "target-arrow-shape": "none", width: 1 } as any },
  { selector: "edge.unit-edge", style: { "line-color": "#000", "target-arrow-color": "#000", width: 2 } as any },
  { selector: "edge.hover, edge:selected", style: {
    label: "data(label)", "font-size": 10, "font-family": "Bricolage Grotesque, system-ui", color: "#000", "text-rotation": "autorotate",
    "text-background-color": "#fff", "text-background-opacity": 1, "text-background-padding": "3px", "text-background-shape": "roundrectangle", opacity: 1,
  } as any },
  { selector: "edge.peer", style: { display: "none" } as any },
  { selector: "edge.peer.hover", style: { display: "element", opacity: 1 } as any },
  { selector: ".faded", style: { opacity: 0.12 } as any },
  { selector: "node.faded", style: { "text-opacity": 0.2 } as any },
];

export const EcosystemGraph = forwardRef<GraphHandle, {
  graph: Graph; layout: Layout; impact: Impact | null; selected: Selection;
  onSelect: (s: Selection) => void; onExpand: (id: string) => void; height?: number | string; insetLeft?: number;
}>(function EcosystemGraph({ graph, layout, impact, selected, onSelect, onExpand, height = "100%", insetLeft = 0 }, ref) {
  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const cb = useRef({ onSelect, onExpand });
  cb.current = { onSelect, onExpand };

  // floating panels cover the left edge: shrink the zoom so the graph fits beside them, then centre it there
  const shift = (c: Core) => {
    if (!insetLeft) return;
    const w = c.width();
    c.zoom({ level: c.zoom() * Math.max(0.4, (w - insetLeft) / w), renderedPosition: { x: w / 2, y: c.height() / 2 } });
    c.panBy({ x: insetLeft / 2, y: 0 });
  };

  useImperativeHandle(ref, () => ({
    fit: () => { const c = cy.current; if (c) { c.fit(c.elements(), 40); shift(c); } },
    png: () => cy.current?.png({ full: true, scale: 2, bg: "#f2f2f4" }),
    zoom: (f) => { const c = cy.current; if (c) c.animate({ zoom: { level: c.zoom() * f, renderedPosition: { x: c.width() / 2, y: c.height() / 2 } } }, { duration: 200 }); },
  }), []);

  useEffect(() => {
    const c = cytoscape({ container: box.current, style: STYLE, minZoom: 0.15, maxZoom: 3, wheelSensitivity: 0.25, boxSelectionEnabled: false });
    cy.current = c;
    const neighbourhood = (n: cytoscape.NodeSingular) => n.closedNeighborhood();
    c.on("tap", "node", (e: EventObject) => { if (!e.target.hasClass("sector")) cb.current.onSelect({ kind: "node", id: e.target.id() }); });
    c.on("tap", "edge", (e: EventObject) => cb.current.onSelect({ kind: "edge", id: e.target.id() }));
    c.on("tap", (e: EventObject) => { if (e.target === c) cb.current.onSelect(null); });
    c.on("dbltap", "node", (e: EventObject) => { if (!e.target.hasClass("sector")) cb.current.onExpand(e.target.id()); });
    c.on("mouseover", "node", (e: EventObject) => {
      if (e.target.hasClass("sector")) return;
      const keep = neighbourhood(e.target);
      c.elements().not(keep).not(".sector").addClass("faded");
      keep.edges().addClass("hover");
      box.current!.style.cursor = "pointer";
    });
    c.on("mouseout", "node", () => { c.elements().removeClass("faded"); c.edges().removeClass("hover"); box.current!.style.cursor = "default"; });
    c.on("mouseover", "edge", (e: EventObject) => e.target.addClass("hover"));
    c.on("mouseout", "edge", (e: EventObject) => e.target.removeClass("hover"));
    return () => c.destroy();
  }, []);

  // Live physics (d3-force) drives node positions: nodes burst out from the focus, settle, follow a dragged node on
  // springs and drift gently while idle. In the ecosystem layout a soft pull keeps each node on its side.
  useEffect(() => {
    const c = cy.current;
    if (!c) return;
    c.elements().remove();
    const targets = layout === "ecosystem" ? ecosystemPositions(graph) : null;
    const els = elements(graph, impact, layout).map((el) => (el.group === "nodes" && !String(el.classes || "").includes("sector")
      ? { ...el, position: { x: (Math.random() - 0.5) * 30, y: (Math.random() - 0.5) * 30 } } : el));
    c.add(els);
    const calm = reducedMotion();
    const nodes: SimNode[] = graph.nodes.map((n) => {
      const t = targets?.get(n.id);
      const el = c.getElementById(n.id);
      return { id: n.id, x: el.position("x"), y: el.position("y"), r: (Number(el.data("size")) || 34) / 2, tx: t?.x, ty: t?.y,
        phase: Math.random() * Math.PI * 2, amp: calm || n.id === graph.focus ? 0 : 3 + Math.random() * 3, speed: 0.45 + Math.random() * 0.5 };
    });
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const focus = byId.get(graph.focus);
    if (focus) { focus.fx = 0; focus.fy = 0; }
    const links: SimLink[] = graph.edges.filter((e) => byId.has(e.source) && byId.has(e.target))
      .map((e) => ({ source: e.source, target: e.target, focusEdge: e.source === graph.focus || e.target === graph.focus, s: e.strength || 0.5 }));
    const sim: Simulation<SimNode, SimLink> = forceSimulation(nodes)
      .force("link", forceLink<SimNode, SimLink>(links).id((d) => d.id)
        .distance((l) => (l.focusEdge ? 170 + (1 - l.s) * 120 : 240)).strength((l) => (l.focusEdge ? 0.22 : 0.025)))
      .force("charge", forceManyBody<SimNode>().strength(-430).distanceMax(1100))
      .force("collide", forceCollide<SimNode>((d) => d.r + 24).strength(0.9))
      .force("x", forceX<SimNode>((d) => d.tx ?? 0).strength(targets ? 0.09 : 0.03))
      .force("y", forceY<SimNode>((d) => d.ty ?? 0).strength(targets ? 0.09 : 0.03))
      .velocityDecay(0.32).alphaDecay(0.022);

    // one render loop: physics position plus a small idle float
    let raf = 0, fitted = false;
    const t0 = performance.now();
    const frame = (now: number) => {
      const t = (now - t0) / 1000;
      c.batch(() => nodes.forEach((n) => {
        const el = c.getElementById(n.id);
        if (el.empty() || el.grabbed()) return;
        el.position({ x: (n.x || 0) + Math.sin(t * n.speed + n.phase) * n.amp, y: (n.y || 0) + Math.cos(t * n.speed * 0.8 + n.phase) * n.amp });
      }));
      if (!fitted && now - t0 > 1100) { fitted = true; c.animate({ fit: { eles: c.elements(), padding: 40 } }, { duration: 350, complete: () => shift(c) }); }
      if (!calm || sim.alpha() > sim.alphaMin()) raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);

    const onGrab = (e: EventObject) => { const n = byId.get(e.target.id()); if (!n) return; const p = e.target.position(); n.fx = p.x; n.fy = p.y; sim.alphaTarget(0.3).restart(); };
    const onDrag = (e: EventObject) => { const n = byId.get(e.target.id()); if (!n) return; const p = e.target.position(); n.fx = p.x; n.fy = p.y; };
    const onFree = (e: EventObject) => {
      const n = byId.get(e.target.id());
      if (n && n.id !== graph.focus) { n.fx = null; n.fy = null; }
      sim.alphaTarget(0);
      if (calm) raf = requestAnimationFrame(frame);
    };
    c.on("grab", "node", onGrab);
    c.on("drag", "node", onDrag);
    c.on("free", "node", onFree);
    return () => {
      sim.stop();
      cancelAnimationFrame(raf);
      c.off("grab", "node", onGrab);
      c.off("drag", "node", onDrag);
      c.off("free", "node", onFree);
    };
  }, [graph, layout, impact]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const c = cy.current;
    if (!c) return;
    c.$(":selected").unselect();
    if (selected) c.getElementById(selected.id).select();
  }, [selected, graph]);

  return <div ref={box} style={{ width: "100%", height, background: "radial-gradient(circle, rgb(0 0 0 / .07) 1px, transparent 1px) 0 0 / 22px 22px" }} />;
});
