import { useEffect, useMemo, useRef, useState } from "react";
import { heat, isNum, pct } from "../lib/format";

export type Tile = { key: string; label: string; value: number; change: number | null; sub?: string };
type Rect = Tile & { x: number; y: number; w: number; h: number };

/** Squarified treemap (Bruls et al.): tiles sized by value, tinted by change. */
function squarify(items: Tile[], x: number, y: number, w: number, h: number): Rect[] {
  const total = items.reduce((a, b) => a + b.value, 0);
  if (!items.length || total <= 0 || w <= 0 || h <= 0) return [];
  const scale = (w * h) / total;
  const nodes = items.map((t) => ({ t, a: t.value * scale }));
  const out: Rect[] = [];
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

export function Treemap({ tiles, height = 380, onPick, scale = 3 }: { tiles: Tile[]; height?: number; onPick?: (t: Tile) => void; scale?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(800);
  useEffect(() => {
    const ro = new ResizeObserver(() => ref.current && setW(ref.current.clientWidth));
    if (ref.current) ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  const rects = useMemo(() => squarify([...tiles].filter((t) => t.value > 0).sort((a, b) => b.value - a.value), 0, 0, w, height), [tiles, w, height]);
  return (
    <div ref={ref} style={{ position: "relative", height, background: "var(--hairline)" }}>
      {rects.map((r) => {
        const big = r.w > 90 && r.h > 46;
        return (
          <div key={r.key} onClick={() => onPick?.(r)} title={`${r.label} · ${pct(r.change)}${r.sub ? ` · ${r.sub}` : ""}`}
            style={{
              position: "absolute", left: r.x, top: r.y, width: Math.max(0, r.w - 1), height: Math.max(0, r.h - 1), cursor: onPick ? "pointer" : "default",
              background: isNum(r.change) ? `linear-gradient(${heat(r.change, scale)}, ${heat(r.change, scale)}), #fff` : "#fff",
              padding: big ? "8px 10px" : 3, overflow: "hidden", display: "flex", flexDirection: "column", justifyContent: "space-between",
            }}>
            {r.w > 40 && r.h > 22 && <div className="label ellipsis" style={{ fontWeight: 600, fontSize: big ? 12 : 10 }}>{r.label}</div>}
            {big && <div className={`num ${isNum(r.change) ? (r.change > 0 ? "up" : r.change < 0 ? "dn" : "") : ""}`} style={{ fontFamily: "var(--display)", fontWeight: 600, fontSize: r.w > 160 && r.h > 80 ? 20 : 14 }}>{pct(r.change)}</div>}
          </div>
        );
      })}
    </div>
  );
}
