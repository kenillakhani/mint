import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, type Quote, type Row } from "./api";
import { useLiveEvents } from "./hooks";

type Universe = {
  rows: Row[];
  bySymbol: Map<string, Row>;
  asOf: string | null;
  quotesAt: string | null;
  loading: boolean;
  error: string | null;
  reload: () => void;
};

const Ctx = createContext<Universe | null>(null);

/** The whole tradable universe, loaded once and kept current by overlaying live quotes as they stream in. */
export function UniverseProvider({ children }: { children: ReactNode }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [asOf, setAsOf] = useState<string | null>(null);
  const [quotesAt, setQuotesAt] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const inflight = useRef(false);

  const load = useCallback(() => {
    setLoading(true);
    api.universe()
      .then((d) => { setRows(d.rows); setAsOf(d.as_of); setQuotesAt(d.quotes_as_of); setError(null); })
      .catch((e) => setError(String(e.message || e)))
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);

  const overlay = useCallback(async () => {
    if (inflight.current) return;
    inflight.current = true;
    try {
      const q = await api.quotes();
      setQuotesAt(q.as_of);
      setRows((prev) => prev.map((r) => {
        const x: Quote | undefined = q.quotes[r.symbol];
        return x && x.ltp != null ? { ...r, ltp: x.ltp, chg: x.pct_change ?? r.chg } : r;
      }));
    } catch { /* keep last good rows */ } finally { inflight.current = false; }
  }, []);

  useLiveEvents((e) => { if (e.type === "quotes") overlay(); });

  const bySymbol = useMemo(() => new Map(rows.map((r) => [r.symbol, r])), [rows]);
  const value = useMemo(() => ({ rows, bySymbol, asOf, quotesAt, loading, error, reload: load }), [rows, bySymbol, asOf, quotesAt, loading, error, load]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useUniverse() {
  const u = useContext(Ctx);
  if (!u) throw new Error("UniverseProvider missing");
  return u;
}
