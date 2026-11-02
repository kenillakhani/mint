// Typed client for the MINT JSON API (src/mint/web/app.py). All money values are INR; percentages are in percent.

export type Row = {
  symbol: string;
  name: string;
  industry: string | null;
  tags: string[]; // index membership: N50 | N100 | N500, screen membership: P1 | P2 | P3
  coverage: "full" | "price";
  ltp: number | null;
  chg: number | null;
  r1w: number | null;
  r1m: number | null;
  r3m: number | null;
  r6m: number | null;
  r1y: number | null;
  high52: number | null;
  low52: number | null;
  from_high: number | null;
  mcap: number | null;
  pe: number | null;
  pb: number | null;
  ps: number | null;
  ev_ebitda: number | null;
  roe: number | null;
  roce: number | null;
  op_margin: number | null;
  net_margin: number | null;
  de: number | null;
  fcf_yield: number | null;
  rev_yoy: number | null;
  ni_yoy: number | null;
  margin_chg: number | null;
  rsi: number | null;
  trend: string | null;
  vol_ratio: number | null;
  adv: number | null;
  turnover: number | null;
  atr_pct: number | null;
  mom: number | null;
  mom_pct: number | null;
  rev_pct: number | null;
  score: number | null;
  setup: string | null;
  rr: number | null;
  links: number;
  notes: number;
  signal?: { kind: string; title: string; direction: string } | null;
};

export type Quote = { symbol: string; ltp: number | null; pct_change: number | null; change: number | null; as_of?: string };

export type IndexQuote = {
  name: string; last: number | null; change: number | null; pct_change: number | null;
  advances?: number | null; declines?: number | null; as_of?: string | null; spark?: number[];
};

export type NewsItem = {
  news_id: string;
  kind: "filing" | "news";
  source: string;
  source_label: string;
  title: string;
  summary: string | null;
  url: string | null;
  published_at: string | null;
  category: string | null;
  materiality: string | null;
  symbols: string[];
  industry: string | null;
};

export type GNode = {
  id: string; label: string; type: string; symbol: string | null; industry: string | null; listed: boolean;
  depth: number; degree: number; chg?: number | null; mcap?: number | null; ltp?: number | null;
  parent?: GNode | null;
};
export type GEdge = {
  id: string; source: string; target: string; rel_type: string; label: string; sign: string;
  strength: number; confidence: number; status: string; created_by: string; rationale: string | null; corroboration: number;
};
export type Graph = { focus: string; nodes: GNode[]; edges: GEdge[]; mapped: boolean; stats?: Record<string, unknown> };
export type ImpactRow = { id: string; label: string; symbol: string | null; sign: number; score: number; depth: number; path: string[] };

export type SearchHit = { id: string; label: string; type: string; symbol: string | null; match?: string; industry?: string | null };

export type Market = {
  as_of: string | null;
  indices: IndexQuote[];
  breadth: { up: number; down: number; flat: number };
  industries: { industry: string; n: number; mcap: number; chg: number | null; r1w: number | null; r1m: number | null; r3m: number | null }[];
  live: boolean;
};

export type Company = {
  symbol: string; name: string; industry: string | null; isin: string | null; tags: string[]; coverage: "full" | "price";
  row: Row | null;
  quote: Quote | null;
  analysis: any | null;
  quarters: { period_end: string; revenue: number | null; operating_income: number | null; net_income: number | null; eps_diluted: number | null }[];
  segments: { segment: string; revenue: number | null; share: number | null; period_end: string }[];
  peers: Row[];
  actions: { ex_date: string; action_type: string; value: number }[];
  notes: string[];
  graph: { mapped: boolean; links: number; aliases: string[] };
};

export type Plan = {
  setup: string; status: string; entry: number | null; stop: number | null; filter_label: string | null;
  targets: { price: number; method: string; structural: boolean }[];
  rr_net: number | null; rr_gross: number | null; upside_pct: number | null; downside_pct: number | null;
  filter_failures: string[]; rationale: string[]; failure_modes: string[];
};
export type Idea = {
  id: string; symbol: string; name: string; industry: string | null;
  kind: "setup" | "watch" | "catalyst" | "trigger" | "screen"; signal: string; direction: "long" | "short" | "neutral";
  title: string; detail: string; evidence: string; ltp: number | null; chg: number | null; mcap: number | null; live: boolean;
  plan: Plan | null; qualifying?: boolean; provisional?: boolean; spark?: number[] | null; trigger_level?: number | null;
  value?: number | null; news_id?: string; url?: string | null; published_at?: string; source?: string;
  screens?: string[]; mom_pct?: number | null; rev_pct?: number | null; watch?: Record<string, number | string | null>;
};
export type Evidence = { verdict: "edge" | "no_edge" | "untested"; label: string; link?: string };
export type Ideas = { as_of: string | null; live: boolean; session: string | null; ideas: Idea[]; counts: Record<string, number>; evidence: Record<string, Evidence> };

async function get<T>(url: string, signal?: AbortSignal): Promise<T> {
  const r = await fetch(url, { signal, headers: { Accept: "application/json" } });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try { const j = await r.json(); msg = j.detail || msg; } catch { /* not json */ }
    throw new Error(msg);
  }
  return r.json() as Promise<T>;
}

const qs = (p: Record<string, string | number | boolean | undefined | null | string[]>) => {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(p)) {
    if (v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length)) continue;
    u.set(k, Array.isArray(v) ? v.join(",") : String(v));
  }
  const s = u.toString();
  return s ? `?${s}` : "";
};

export const api = {
  universe: (s?: AbortSignal) => get<{ rows: Row[]; as_of: string | null; quotes_as_of: string | null }>("/api/universe", s),
  market: (s?: AbortSignal) => get<Market>("/api/market", s),
  ideas: (s?: AbortSignal) => get<Ideas>("/api/ideas", s),
  quotes: (s?: AbortSignal) => get<{ as_of: string | null; quotes: Record<string, Quote> }>("/api/quotes", s),
  company: (sym: string, s?: AbortSignal) => get<Company>(`/api/company/${encodeURIComponent(sym)}`, s),
  bars: (sym: string, s?: AbortSignal) => get<{ candles: any[]; volume: any[]; sma20: any[]; sma50: any[]; sma200: any[]; adjusted: boolean }>(`/api/bars/${encodeURIComponent(sym)}`, s),
  news: (p: { limit?: number; before?: string; q?: string; sources?: string[]; kinds?: string[]; symbols?: string[]; categories?: string[]; materiality?: string }, s?: AbortSignal) =>
    get<{ items: NewsItem[]; sources: { source: string; label: string; n: number }[]; live: boolean }>(`/api/news${qs(p)}`, s),
  graph: (id: string, p: { depth?: number; types?: string[]; industry?: boolean }, s?: AbortSignal) =>
    get<Graph>(`/api/graph/${encodeURIComponent(id)}${qs(p)}`, s),
  impact: (id: string, shock: number, s?: AbortSignal) => get<{ rows: ImpactRow[] }>(`/api/graph/${encodeURIComponent(id)}/impact${qs({ shock })}`, s),
  search: (q: string, s?: AbortSignal) => get<{ hits: SearchHit[] }>(`/api/search${qs({ q })}`, s),
  research: async (sym: string) => {
    const r = await fetch(`/api/company/${encodeURIComponent(sym)}/research`, { method: "POST" });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || r.statusText);
    return j;
  },
};
