// Number formatting for Indian markets: crore/lakh units, signed percentages, compact times.

export const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

export const num = (v: number | null | undefined, d = 2) =>
  isNum(v) ? v.toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }) : "–";

export const pct = (v: number | null | undefined, d = 2, sign = true) => {
  if (!isNum(v)) return "–";
  const r = Number(v.toFixed(d));
  if (r === 0) return `${(0).toFixed(d)}%`; // never "-0.0%"
  return `${sign && r > 0 ? "+" : ""}${r.toFixed(d)}%`;
};

/** INR → crore (1 cr = 1e7). Large values switch to lakh crore. */
export const cr = (v: number | null | undefined) => {
  if (!isNum(v)) return "–";
  const c = v / 1e7;
  if (Math.abs(c) >= 1e5) return `₹${(c / 1e5).toFixed(2)}L cr`;
  if (Math.abs(c) >= 100) return `₹${Math.round(c).toLocaleString("en-IN")} cr`;
  return `₹${c.toFixed(1)} cr`;
};

export const cls = (v: number | null | undefined) => (isNum(v) ? (v > 0 ? "up" : v < 0 ? "dn" : "") : "");

/** Background tint scaled by magnitude, for heat cells. */
export const heat = (v: number | null | undefined, scale = 5) => {
  if (!isNum(v) || v === 0) return undefined;
  const a = Math.min(Math.abs(v) / scale, 1) * 0.28 + 0.04;
  return v > 0 ? `rgb(29 156 30 / ${a})` : `rgb(201 12 44 / ${a})`;
};

export const ago = (iso: string | null | undefined) => {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  const s = Math.max(0, (Date.now() - t) / 1000);
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  if (s < 86400 * 7) return `${Math.floor(s / 86400)}d`;
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
};

export const hhmm = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) : "";

export const dayKey = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: "Asia/Kolkata" }) : "Undated";

export const titleCase = (s: string | null | undefined) =>
  (s || "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
