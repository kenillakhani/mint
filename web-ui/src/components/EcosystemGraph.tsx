import cytoscape, { type Core, type ElementDefinition, type EventObject } from "cytoscape";
import fcose from "cytoscape-fcose";
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import type { GEdge, GNode, Graph } from "../lib/api";
import { isNum } from "../lib/format";

cytoscape.use(fcose);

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
  const units = new Map<string, string>();
  g.edges.forEach((e) => { if (e.rel_type === "subsidiary_of" && e.target === g.focus) units.set(e.source, g.nodes.find((n) => n.id === e.source)?.label || e.source); });
  if (!units.size) return g;
  const short = (s: string) => s.replace(/\b(Limited|Ltd\.?|Private|Pvt\.?)\b/gi, "").replace(/^Reliance\s+/i, "").trim();
  const best = new Map<string, GEdge>();
  for (const e of g.edges) {
    if (e.rel_type === "subsidiary_of" && units.has(e.source) && e.target === g.focus) continue;
    const su = units.get(e.source), tu = units.get(e.target);
    const src = su ? g.focus : e.source, tgt = tu ? g.focus : e.target;
    if (src === tgt) continue;
    const unit = su || tu;
    const ne: GEdge = unit ? { ...e, source: src, target: tgt, label: `${short(unit)} · ${e.label}` } : e;
    const k = [src, tgt].sort().join("|") + "|" + e.rel_type;
    const cur = best.get(k);
    if (!cur || ne.strength * ne.confidence > cur.strength * cur.confidence) best.set(k, ne);
  }
  return { ...g, nodes: g.nodes.filter((n) => !units.has(n.id)), edges: [...best.values()] };
}

const SECTORS: Record<Exclude<Side, "unit">, [number, number]> = {
  down: [-55, 55], rival: [62, 118], up: [125, 235], ally: [242, 298], industry: [300, 318],
};

const STRETCH = 1.55; // canvases are wide: spread the rings into an ellipse

function ecosystemPositions(g: Graph): Map<string, { x: number; y: number }> {
  const pos = new Map<string, { x: number; y: number }>();
  pos.set(g.focus, { x: 0, y: 0 });
  const side = sides(g);
  const byNode = new Map(g.nodes.map((n) => [n.id, n]));
  const weight = (id: string) => byNode.get(id)?.mcap || 0;
  const groups = new Map<Side, string[]>();
  side.forEach((s, id) => { if (byNode.has(id)) groups.set(s, [...(groups.get(s) || []), id]); });

  const units = (groups.get("unit") || []).sort();
  const unitR = Math.max(150, units.length * 24);
  units.forEach((id, i) => {
    const a = (-90 + (360 / Math.max(units.length, 1)) * i) * (Math.PI / 180);
    pos.set(id, { x: Math.cos(a) * unitR, y: Math.sin(a) * unitR });
  });
  const outer = units.length ? unitR + 230 : 380;

  (Object.keys(SECTORS) as Exclude<Side, "unit">[]).forEach((s) => {
    const ids = (groups.get(s) || []).sort((a, b) => weight(b) - weight(a));
    if (!ids.length) return;
    const [a0, a1] = SECTORS[s];
    const perRing = Math.max(4, Math.round((a1 - a0) / 9));
    ids.forEach((id, i) => {
      const ring = Math.floor(i / perRing);
      const inRing = Math.min(perRing, ids.length - ring * perRing);
      const k = i % perRing;
      const t = inRing === 1 ? 0.5 : k / (inRing - 1);
      const stagger = ring % 2 ? (a1 - a0) / perRing / 2 : 0;
      const a = (a0 + (a1 - a0) * t + stagger) * (Math.PI / 180);
      const r = outer + ring * 120;
      pos.set(id, { x: Math.cos(a) * r * STRETCH, y: Math.sin(a) * r });
    });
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

function sectorLabels(g: Graph): ElementDefinition[] {
  const side = sides(g);
  const counts = new Map<Side, number>();
  side.forEach((s) => counts.set(s, (counts.get(s) || 0) + 1));
  const nUnits = counts.get("unit") || 0;
  const inner = (nUnits ? Math.max(150, nUnits * 24) + 230 : 380) - 125;
  return (Object.keys(SECTORS) as Exclude<Side, "unit">[]).filter((s) => counts.get(s) && s !== "industry").map((s) => {
    const [a0, a1] = SECTORS[s];
    const a = ((a0 + a1) / 2) * (Math.PI / 180);
    const r = inner;
    return { group: "nodes", data: { id: `__label_${s}`, label: `${SIDE_LABEL[s]} · ${counts.get(s)}`.toUpperCase() }, classes: "sector",
      position: { x: Math.cos(a) * r * STRETCH, y: Math.sin(a) * r }, selectable: false, grabbable: false } as ElementDefinition;
  });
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
  return [...(layout === "ecosystem" ? sectorLabels(g) : []), ...nodes, ...edges];
}

const STYLE: cytoscape.StylesheetStyle[] = [
  { selector: "node", style: {
    width: "data(size)", height: "data(size)", "background-color": "data(fill)", "border-width": 1.5, "border-color": "data(ring)",
    label: "data(label)", "font-family": "Bricolage Grotesque, system-ui", "font-size": 12, "font-weight": 600, color: "#000",
    "text-valign": "bottom", "text-margin-y": 6, "text-background-color": "#f2f2f4", "text-background-opacity": 0.85,
    "text-background-padding": "2px", "text-background-shape": "roundrectangle", "transition-property": "opacity, border-width", "transition-duration": 200,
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
  { selector: "edge.peer", style: { opacity: 0.18 } as any },
  { selector: "edge.peer.hover", style: { opacity: 1 } as any },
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

  useEffect(() => {
    const c = cy.current;
    if (!c) return;
    c.elements().remove();
    c.add(elements(graph, impact, layout));
    const opts = layout === "ecosystem"
      ? { name: "preset", fit: true, padding: 40, animate: false }
      : { name: "fcose", quality: "proof", animate: true, animationDuration: 500, randomize: true, nodeRepulsion: 9000, idealEdgeLength: 120, nodeSeparation: 90, padding: 40 };
    const l = c.layout(opts as any);
    l.one("layoutstop", () => shift(c));
    l.run();
  }, [graph, layout, impact]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const c = cy.current;
    if (!c) return;
    c.$(":selected").unselect();
    if (selected) c.getElementById(selected.id).select();
  }, [selected, graph]);

  return <div ref={box} style={{ width: "100%", height, background: "radial-gradient(circle, rgb(0 0 0 / .07) 1px, transparent 1px) 0 0 / 22px 22px" }} />;
});
