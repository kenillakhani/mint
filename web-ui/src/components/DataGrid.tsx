import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

export type Col<T> = {
  key: string;
  label: string;
  title?: string;
  get: (r: T) => number | string | null | undefined;
  render?: (r: T) => ReactNode;
  align?: "r" | "c";
  width?: number;
  sticky?: boolean;
  className?: string;
};

export type Sort = { key: string; dir: 1 | -1 }[];

/** Hairline data grid with multi-column sort (shift-click adds a key) and windowed rendering for thousands of rows. */
export function DataGrid<T>({ rows, cols, sort, onSort, onRow, rowKey, height, rowHeight = 34, selected, empty }: {
  rows: T[];
  cols: Col<T>[];
  sort: Sort;
  onSort: (s: Sort) => void;
  onRow?: (r: T, e: React.MouseEvent) => void;
  rowKey: (r: T) => string;
  height?: number | string;
  rowHeight?: number;
  selected?: string | null;
  empty?: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [scroll, setScroll] = useState(0);
  const [viewH, setViewH] = useState(800);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setViewH(el.clientHeight));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const sorted = useMemo(() => sortRows(rows, cols, sort), [rows, cols, sort]);
  const overscan = 12;
  const start = Math.max(0, Math.floor(scroll / rowHeight) - overscan);
  const end = Math.min(sorted.length, Math.ceil((scroll + viewH) / rowHeight) + overscan);
  const slice = sorted.slice(start, end);

  const clickHead = (c: Col<T>, e: React.MouseEvent) => {
    const i = sort.findIndex((s) => s.key === c.key);
    const numeric = c.align === "r";
    if (e.shiftKey) {
      if (i >= 0) onSort(sort.map((s, j) => (j === i ? { ...s, dir: (s.dir * -1) as 1 | -1 } : s)));
      else onSort([...sort, { key: c.key, dir: numeric ? -1 : 1 }]);
    } else if (i === 0 && sort.length === 1) {
      onSort([{ key: c.key, dir: (sort[0].dir * -1) as 1 | -1 }]);
    } else {
      onSort([{ key: c.key, dir: numeric ? -1 : 1 }]);
    }
  };

  return (
    <div className="grid-wrap" ref={ref} style={{ height }} onScroll={(e) => setScroll((e.target as HTMLDivElement).scrollTop)}>
      <table className="data">
        <thead>
          <tr>
            {cols.map((c) => {
              const i = sort.findIndex((s) => s.key === c.key);
              return (
                <th key={c.key} className={`${c.align || ""}${c.sticky ? " sticky-col" : ""}${i >= 0 ? " sorted" : ""}`}
                  style={{ minWidth: c.width }} title={c.title || "Click to sort, shift-click to add a sort key"} onClick={(e) => clickHead(c, e)}>
                  {c.label}
                  {i >= 0 && <span className="sort-ix">{sort[i].dir < 0 ? "▼" : "▲"}{sort.length > 1 ? i + 1 : ""}</span>}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {start > 0 && <tr style={{ height: start * rowHeight }} aria-hidden="true"><td colSpan={cols.length} style={{ padding: 0, border: 0 }} /></tr>}
          {slice.map((r) => {
            const k = rowKey(r);
            return (
              <tr key={k} className={selected === k ? "sel" : ""} onClick={(e) => onRow?.(r, e)} style={{ height: rowHeight }}>
                {cols.map((c) => (
                  <td key={c.key} className={`${c.align || ""}${c.sticky ? " sticky-col" : ""} ${c.className || ""}`}>
                    {c.render ? c.render(r) : fmtDefault(c.get(r))}
                  </td>
                ))}
              </tr>
            );
          })}
          {end < sorted.length && <tr style={{ height: (sorted.length - end) * rowHeight }} aria-hidden="true"><td colSpan={cols.length} style={{ padding: 0, border: 0 }} /></tr>}
        </tbody>
      </table>
      {!sorted.length && (empty || <div className="empty">Nothing matches.</div>)}
    </div>
  );
}

function fmtDefault(v: unknown) {
  if (v == null || (typeof v === "number" && !Number.isFinite(v))) return <span className="faint">–</span>;
  return typeof v === "number" ? <span className="num">{v.toLocaleString("en-IN", { maximumFractionDigits: 2 })}</span> : String(v);
}

export function sortRows<T>(rows: T[], cols: Col<T>[], sort: Sort): T[] {
  if (!sort.length) return rows;
  const getters = sort.map((s) => ({ get: cols.find((c) => c.key === s.key)?.get, dir: s.dir })).filter((g) => g.get);
  return [...rows].sort((a, b) => {
    for (const g of getters) {
      const x = g.get!(a), y = g.get!(b);
      const xn = x == null || (typeof x === "number" && !Number.isFinite(x));
      const yn = y == null || (typeof y === "number" && !Number.isFinite(y));
      if (xn && yn) continue;
      if (xn) return 1; // missing values always sink, whatever the direction
      if (yn) return -1;
      const d = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
      if (d) return d * g.dir;
    }
    return 0;
  });
}
