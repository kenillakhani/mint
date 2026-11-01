import { useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { cls, pct } from "../lib/format";
import { useWatchlist, watchlist } from "../lib/hooks";
import { useUniverse } from "../lib/universe";
import { Icon } from "./Icon";

export function Star({ symbol, size = 16 }: { symbol: string; size?: number }) {
  const wl = useWatchlist();
  const on = wl.includes(symbol);
  return (
    <button className="icon-btn sm" style={{ background: "transparent", color: on ? "var(--ink)" : "var(--ink-faint)", width: 26, height: 26 }}
      title={on ? "Remove from watchlist" : "Add to watchlist"}
      onClick={(e) => { e.stopPropagation(); watchlist.toggle(symbol); }}>
      <Icon name="star" size={size} fill={on} />
    </button>
  );
}

/** Symbol pill with today's change; opens the company. */
export function TickerChip({ symbol }: { symbol: string }) {
  const nav = useNavigate();
  const { bySymbol } = useUniverse();
  const r = bySymbol.get(symbol);
  return (
    <span className="ticker-chip" onClick={(e) => { e.stopPropagation(); nav(`/c/${symbol}`); }}>
      <b>{symbol}</b>
      {r?.chg != null && <span className={`num ${cls(r.chg)}`}>{pct(r.chg, 1)}</span>}
    </span>
  );
}

export function Sheet({ title, sub, onClose, children, inline, actions }: {
  title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode; inline?: boolean; actions?: ReactNode;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <>
      {!inline && <div className="scrim" onClick={onClose} />}
      <aside className={`sheet${inline ? " inline" : ""}`} role="dialog">
        <div className="sheet-head">
          <div className="grow">
            <h3 style={{ fontSize: 22 }}>{title}</h3>
            {sub && <div className="label muted" style={{ marginTop: 4 }}>{sub}</div>}
          </div>
          {actions}
          <button className="icon-btn white sm" onClick={onClose} aria-label="Close"><Icon name="close" size={16} /></button>
        </div>
        <div className="sheet-body">{children}</div>
      </aside>
    </>
  );
}

export function Spark({ values, width = 90, height = 26, stroke }: { values: number[]; width?: number; height?: number; stroke?: string }) {
  if (values.length < 2) return null;
  const min = Math.min(...values), max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * width},${height - 2 - ((v - min) / span) * (height - 4)}`).join(" ");
  const up = values[values.length - 1] >= values[0];
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <polyline points={pts} fill="none" stroke={stroke || (up ? "var(--up)" : "var(--down)")} strokeWidth={1.5} strokeLinejoin="round" />
    </svg>
  );
}

/** Data-quality notes live behind one quiet chip instead of being printed across the page. */
export function Notes({ notes }: { notes: string[] }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open]);
  if (!notes.length) return null;
  return (
    <span ref={ref} style={{ position: "relative" }}>
      <button className="chip white" onClick={() => setOpen((o) => !o)} title="Data notes">
        <Icon name="info" size={14} /> {notes.length} data note{notes.length > 1 ? "s" : ""}
      </button>
      {open && (
        <div className="popover" style={{ top: 40, right: 0, width: 360 }}>
          <div className="caps" style={{ marginBottom: 8 }}>Data notes</div>
          <ul style={{ margin: 0, paddingLeft: 18 }} className="label">
            {notes.map((n, i) => <li key={i} style={{ marginBottom: 6 }}>{n}</li>)}
          </ul>
        </div>
      )}
    </span>
  );
}

export function Loading({ h = 200 }: { h?: number }) {
  return <div className="skeleton" style={{ height: h }} />;
}

export function ErrorBox({ error, onRetry }: { error: string; onRetry?: () => void }) {
  return (
    <div className="card empty">
      <h3>Couldn’t load this</h3>
      <p className="label">{error}</p>
      {onRetry && <button className="btn sm" onClick={onRetry}>Try again</button>}
    </div>
  );
}
