import { useEffect, useMemo, useRef, useState } from "react";
import { cls, cr, isNum, num, pct } from "../lib/format";

export type Tile = { key: string; label: string; value: number; change: number | null; name?: string; ltp?: number | null };
export type Group = { key: string; label: string; tiles: Tile[] };
type Rect<T> = T & { x: number; y: number; w: number; h: number };

/** Squarified treemap layout (Bruls, Huizing, van Wijk). Items must be sorted by value, largest first. */
export function squarify<T extends { value: number }>(items: T[], x: number, y: number, w: number, h: number): Rect<T>[] {
  const total = items.reduce((a, b) => a + b.value, 0);
  if (!items.length || total <= 0 || w <= 0 || h <= 0) return [];
  const scale = (w * h) / total;
  const nodes = items.map((t) => ({ t, a: t.value * scale }));
  const out: Rect<T>[] = [];
  let row: typeof nodes = [];
  let rx = x, ry = y, rw = w, rh = h;
  const worst = (r: typeof nodes, side: number) => {
    const s = r.reduce((a, b) => a + b.a, 0);
    const mx = Math.max(...r.map((n) => n.a)), mn = Math.min(...r.map((n) => n.a));
    return Math.max((side * side * mx) / (s * s), (s * s) / (side * side * mn));
  };
  const layout = (r: typeof nodes) => {
    const s = r.reduce((a, b) => a + b.a, 0);
    if (rw >= rh) {
      const cw = s / rh; let cy = ry;
      r.forEach((n) => { const ch = n.a / cw; out.push({ ...n.t, x: rx, y: cy, w: cw, h: ch }); cy += ch; });
      rx += cw; rw -= cw;
    } else {
      const ch = s / rw; let cx = rx;
      r.forEach((n) => { const cw = n.a / ch; out.push({ ...n.t, x: cx, y: ry, w: cw, h: ch }); cx += cw; });
      ry += ch; rh -= ch;
    }
  };
  for (const n of nodes) {
    const side = Math.min(rw, rh);
    if (!row.length || worst([...row, n], side) <= worst(row, side)) row.push(n);
    else { layout(row); row = [n]; }
  }
  if (row.length) layout(row);
  return out;
}

const HEAD = 20;

/** Saturated diverging scale for the map (the table heat() tint is too pale at tile scale). */
function mapColor(v: number | null | undefined, scale: number): { bg: string; fg: string } {
  if (!isNum(v) || Math.abs(v) < 0.05) return { bg: "#f7f7f9", fg: "var(--ink)" };
  const a = Math.min(Math.abs(v) / scale, 1);
  const alpha = 0.12 + a * 0.78;
  const rgb = v > 0 ? "22 135 24" : "201 12 44";
  return { bg: `rgb(${rgb} / ${alpha.toFixed(3)})`, fg: alpha > 0.5 ? "#fff" : "var(--ink)" };
}

/** Sector → stock heatmap. Click a sector header to zoom into it; click a stock to open it; hover for details. */
export function MarketMap({ groups, height = 460, scale = 3, onStock, periodLabel }: {
  groups: Group[]; height?: number; scale?: number; onStock: (key: string) => void; periodLabel: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(900);
  const [zoom, setZoom] = useState<string | null>(null);
  const [hover, setHover] = useState<{ t: Tile; g: string; x: number; y: number } | null>(null);
  useEffect(() => {
    const ro = new ResizeObserver(() => ref.current && setW(ref.current.clientWidth));
    if (ref.current) ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);

  const shown = useMemo(() => {
    const gs = groups.map((g) => ({ ...g, tiles: g.tiles.filter((t) => t.value > 0).sort((a, b) => b.value - a.value) }))
      .map((g) => ({ ...g, value: g.tiles.reduce((a, t) => a + t.value, 0) })).filter((g) => g.value > 0).sort((a, b) => b.value - a.value);
    return zoom ? gs.filter((g) => g.key === zoom) : gs;
  }, [groups, zoom]);

  const layout = useMemo(() => squarify(shown, 0, 0, w, height).map((g) => {
    const head = g.h > HEAD * 2 && g.w > 40 ? HEAD : 0;
    const chg = weighted(g.tiles);
    return { ...g, head, chg, tiles: squarify(g.tiles, g.x + 1, g.y + head, g.w - 2, g.h - head - 1) };
  }), [shown, w, height]);

  const zoomed = zoom ? groups.find((g) => g.key === zoom) : null;
  return (
    <div>
      <div className="row label" style={{ padding: "0 20px 10px", gap: 8, minHeight: 24 }}>
        {zoomed ? <>
          <button className="dot-link" onClick={() => setZoom(null)}><span>All sectors</span></button>
          <span className="faint">/</span><b>{zoomed.label}</b>
          <span className={`num ${cls(weighted(zoomed.tiles))}`}>{pct(weighted(zoomed.tiles))}</span>
          <span className="faint">{zoomed.tiles.length} stocks · cap-weighted {periodLabel}</span>
        </> : <span className="muted">Tiles sized by market cap, coloured by {periodLabel} change. Click a sector to zoom in.</span>}
      </div>
      <div ref={ref} style={{ position: "relative", height, background: "var(--panel-grey)", overflow: "hidden" }} onMouseLeave={() => setHover(null)}>
        {layout.map((g) => (
          <div key={g.key}>
            {g.head > 0 && (
              <div onClick={() => setZoom(zoom ? null : g.key)} title={zoom ? "Back to all sectors" : `Zoom into ${g.label}`}
                style={{ position: "absolute", left: g.x + 1, top: g.y, width: g.w - 2, height: g.head, display: "flex", alignItems: "center", gap: 6,
                  padding: "0 6px", fontSize: 11, fontWeight: 600, cursor: "zoom-in", color: "var(--ink-soft)", overflow: "hidden", whiteSpace: "nowrap" }}>
                <span className="ellipsis">{g.label}</span>
                {g.w > 120 && <span className={`num ${cls(g.chg)}`} style={{ fontWeight: 500 }}>{pct(g.chg, 1)}</span>}
              </div>
            )}
            {g.tiles.map((t) => {
              const side = Math.min(t.w, t.h);
              const fs = Math.min(22, side / 3.6, (t.w - 8) / (t.label.length * 0.7));
              const col = mapColor(t.change, scale);
              return (
                <div key={t.key} onClick={() => onStock(t.key)}
                  onMouseMove={(e) => { const b = ref.current!.getBoundingClientRect(); setHover({ t, g: g.label, x: e.clientX - b.left, y: e.clientY - b.top }); }}
                  style={{ position: "absolute", left: t.x, top: t.y, width: Math.max(0, t.w - 1), height: Math.max(0, t.h - 1), cursor: "pointer",
                    background: `linear-gradient(${col.bg}, ${col.bg}), #fff`, color: col.fg,
                    display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", overflow: "hidden", lineHeight: 1.1,
                    outline: hover?.t.key === t.key ? "2px solid var(--ink)" : undefined, outlineOffset: -2, zIndex: hover?.t.key === t.key ? 2 : 1 }}>
                  {fs >= 7.5 && t.h > 12 && <span style={{ fontSize: fs, fontWeight: 600, letterSpacing: .2, whiteSpace: "nowrap" }}>{t.label}</span>}
                  {fs >= 9 && t.h > fs * 2.6 && <span className="num" style={{ fontSize: Math.max(9, fs * 0.72), opacity: .9 }}>{pct(t.change, 1)}</span>}
                </div>
              );
            })}
          </div>
        ))}
        {hover && (
          <div className="popover" style={{ position: "absolute", left: Math.min(hover.x + 14, w - 250), top: Math.min(hover.y + 14, height - 110), width: 236, padding: 12, pointerEvents: "none", zIndex: 5, animation: "none" }}>
            <div className="row between"><span className="sym">{hover.t.label}</span><span className={`num sym ${cls(hover.t.change)}`}>{pct(hover.t.change)}</span></div>
            <div className="label muted ellipsis">{hover.t.name}</div>
            <div className="row between label" style={{ marginTop: 6 }}><span className="muted">{hover.g}</span><span className="num">{num(hover.t.ltp)}</span></div>
            <div className="row between label"><span className="muted">Market cap</span><span className="num">{cr(hover.t.value)}</span></div>
          </div>
        )}
      </div>
    </div>
  );
}

function weighted(tiles: Tile[]) {
  let s = 0, wsum = 0;
  tiles.forEach((t) => { if (isNum(t.change)) { s += t.change * t.value; wsum += t.value; } });
  return wsum ? s / wsum : null;
}
