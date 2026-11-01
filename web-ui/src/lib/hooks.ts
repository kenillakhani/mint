import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { NewsItem } from "./api";

/** Fetch with abort on unmount / dependency change. */
export function useFetch<T>(fn: (signal: AbortSignal) => Promise<T>, deps: unknown[]) {
  const [state, setState] = useState<{ data: T | null; error: string | null; loading: boolean }>({ data: null, error: null, loading: true });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const ac = new AbortController();
    setState((s) => ({ ...s, loading: true, error: null }));
    fn(ac.signal)
      .then((data) => setState({ data, error: null, loading: false }))
      .catch((e) => { if (!ac.signal.aborted) setState({ data: null, error: String(e.message || e), loading: false }); });
    return () => ac.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, reload };
}

/** localStorage-backed state; storage can throw (private mode), so every access is guarded. */
export function useStored<T>(key: string, initial: T) {
  const [v, setV] = useState<T>(() => {
    try { const s = localStorage.getItem(key); return s ? (JSON.parse(s) as T) : initial; } catch { return initial; }
  });
  useEffect(() => { try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* ignore */ } }, [key, v]);
  return [v, setV] as const;
}

// ---------------------------------------------------------------- watchlist (shared across views)
const WL_KEY = "mint.watchlist";
let wl: string[] = (() => { try { return JSON.parse(localStorage.getItem(WL_KEY) || "[]"); } catch { return []; } })();
const wlSubs = new Set<() => void>();
export const watchlist = {
  get: () => wl,
  toggle(sym: string) {
    wl = wl.includes(sym) ? wl.filter((s) => s !== sym) : [...wl, sym];
    try { localStorage.setItem(WL_KEY, JSON.stringify(wl)); } catch { /* ignore */ }
    wlSubs.forEach((f) => f());
  },
  subscribe(f: () => void) { wlSubs.add(f); return () => { wlSubs.delete(f); }; },
};
export const useWatchlist = () => useSyncExternalStore(watchlist.subscribe, watchlist.get);

// ---------------------------------------------------------------- live stream (one EventSource for the app)
type LiveEvent = { type: string; items?: NewsItem[]; as_of?: string; [k: string]: unknown };
type LiveState = { connected: boolean; lastEvent: string | null; quotesAt: string | null; marketOpen: boolean | null };
let liveState: LiveState = { connected: false, lastEvent: null, quotesAt: null, marketOpen: null };
const liveSubs = new Set<() => void>();
const eventSubs = new Set<(e: LiveEvent) => void>();
let es: EventSource | null = null;

function setLive(p: Partial<LiveState>) { liveState = { ...liveState, ...p }; liveSubs.forEach((f) => f()); }

function ensureStream() {
  if (es || typeof EventSource === "undefined") return;
  es = new EventSource("/api/stream");
  es.onopen = () => setLive({ connected: true });
  es.onerror = () => setLive({ connected: false });
  es.onmessage = (m) => {
    let e: LiveEvent;
    try { e = JSON.parse(m.data); } catch { return; }
    const p: Partial<LiveState> = { lastEvent: new Date().toISOString(), connected: true };
    if (e.type === "quotes" && e.as_of) p.quotesAt = e.as_of;
    if (e.type === "status" && typeof e.market_open === "boolean") p.marketOpen = e.market_open;
    setLive(p);
    eventSubs.forEach((f) => f(e));
  };
}

export function useLiveState() {
  useEffect(ensureStream, []);
  return useSyncExternalStore((f) => { liveSubs.add(f); return () => { liveSubs.delete(f); }; }, () => liveState);
}

export function useLiveEvents(handler: (e: LiveEvent) => void) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    ensureStream();
    const f = (e: LiveEvent) => ref.current(e);
    eventSubs.add(f);
    return () => { eventSubs.delete(f); };
  }, []);
}

export function useHotkey(key: string, fn: (e: KeyboardEvent) => void, opts: { meta?: boolean; allowInInput?: boolean } = {}) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      const typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable);
      if (typing && !opts.allowInInput) return;
      if (opts.meta && !(e.metaKey || e.ctrlKey)) return;
      if (!opts.meta && (e.metaKey || e.ctrlKey || e.altKey)) return;
      if (e.key.toLowerCase() === key.toLowerCase()) ref.current(e);
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [key, opts.meta, opts.allowInInput]);
}
