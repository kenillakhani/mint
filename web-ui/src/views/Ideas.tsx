import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Icon } from "../components/Icon";
import { PriceChart, type Level } from "../components/PriceChart";
import { ErrorBox, Loading, Sheet, Spark, Star } from "../components/bits";
import { api, type Evidence, type Idea } from "../lib/api";
import { ago, cls, cr, isNum, num, pct } from "../lib/format";
import { useFetch, useLiveEvents, useStored, useWatchlist } from "../lib/hooks";

const KINDS: { key: Idea["kind"] | "all"; label: string; blurb: (live: boolean) => string }[] = [
  { key: "all", label: "All", blurb: () => "" },
  { key: "setup", label: "Setups", blurb: (live) => `Breakout and pullback rules met on ${live ? "today's live bar (provisional until the close)" : "the last close"}. Levels come from the rule.` },
  { key: "watch", label: "Setting up", blurb: () => "One condition away from a setup. Watch the trigger level." },
  { key: "catalyst", label: "Catalysts", blurb: () => "Material filings and headlines from the last 48 hours, with today's price reaction." },
  { key: "trigger", label: "Live triggers", blurb: () => "What today's session is doing against prior sessions." },
  { key: "screen", label: "Tested screens", blurb: () => "Members of the momentum and revenue-growth portfolios. Monthly holding period." },
];

/** Shares for a fixed rupee risk: floor(risk / (entry - stop)), the same rule as analytics.risk.position_size. */
const qtyFor = (risk: number, entry: number | null, stop: number | null) =>
  isNum(entry) && isNum(stop) && entry > stop && risk > 0 ? Math.floor(risk / (entry - stop)) : null;

export function Ideas() {
  const nav = useNavigate();
  const wl = useWatchlist();
  const [params, setParams] = useSearchParams();
  const [risk, setRisk] = useStored("mint.ideas.risk", 10000);
  const [kind, setKind] = useState<Idea["kind"] | "all">((params.get("kind") as Idea["kind"]) || "all");
  const [dir, setDir] = useState<string>("");
  const [onlyQual, setOnlyQual] = useState(false);
  const [onlyWl, setOnlyWl] = useState(false);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Idea | null>(null);
  const { data, error, loading, reload } = useFetch((s) => api.ideas(s), []);
  const last = useRef(0);
  useLiveEvents((e) => {
    if (e.type !== "quotes" && e.type !== "news") return;
    if (Date.now() - last.current < 30000) return;
    last.current = Date.now();
    reload();
  });
  const wantOpen = useRef(params.get("open"));
  useEffect(() => {
    if (!data || !wantOpen.current) return;
    const hit = data.ideas.find((i) => i.id === wantOpen.current);
    if (hit) setOpen(hit);
    wantOpen.current = null;
  }, [data]);
  useEffect(() => { setParams(kind === "all" ? {} : { kind }, { replace: true }); }, [kind, setParams]);

  const filtered = useMemo(() => {
    const t = q.trim().toLowerCase();
    return (data?.ideas || []).filter((i) =>
      (kind === "all" || i.kind === kind) && (!dir || i.direction === dir) && (!onlyQual || i.kind !== "setup" || i.qualifying)
      && (!onlyWl || wl.includes(i.symbol))
      && (!t || i.symbol.toLowerCase().includes(t) || i.name.toLowerCase().includes(t) || (i.industry || "").toLowerCase().includes(t)));
  }, [data, kind, dir, onlyQual, onlyWl, wl, q]);

  const groups = useMemo(() => {
    const order: Idea["kind"][] = ["setup", "watch", "catalyst", "trigger", "screen"];
    return order.map((k) => [k, filtered.filter((i) => i.kind === k)] as const).filter(([, v]) => v.length);
  }, [filtered]);

  if (error) return <main className="page"><ErrorBox error={error} onRetry={reload} /></main>;

  return (
    <main className="page">
      <div className="page-head">
        <div>
          <h1>Ideas</h1>
          <p>
            {data ? <>{data.live ? <><span className="live-dot on" style={{ display: "inline-block", marginRight: 8 }} />Live session {fmtDay(data.session)}</> : <>Based on the close of {fmtDay(data.session)}</>}
              {" · "}{data.ideas.length} ideas across the NIFTY 500 and live market</> : "Scanning the market…"}
          </p>
        </div>
        <label className="row" style={{ gap: 10, background: "var(--paper)", borderRadius: "var(--r-pill)", padding: "4px 6px 4px 18px" }} title="Position size = risk ÷ (entry − stop)">
          <span className="label muted">Risk per trade</span>
          <span className="row" style={{ gap: 2 }}>₹<input className="input sm num" style={{ width: 110, border: 0, paddingLeft: 4 }} inputMode="numeric"
            value={risk.toLocaleString("en-IN")} onChange={(e) => setRisk(Number(e.target.value.replace(/[^\d]/g, "")) || 0)} /></span>
        </label>
      </div>

      <div className="row between wrap" style={{ marginBottom: 14, gap: 12 }}>
        <div className="tabs">
          {KINDS.map((k) => {
            const n = k.key === "all" ? data?.ideas.length : data?.counts[k.key];
            return <button key={k.key} className={`tab${kind === k.key ? " on" : ""}`} onClick={() => setKind(k.key)}>{k.label}{n ? <span style={{ opacity: .55, marginLeft: 6 }}>{n}</span> : null}</button>;
          })}
        </div>
        <div className="row wrap" style={{ gap: 6 }}>
          <div className="seg">{[["", "Any"], ["long", "Long"], ["short", "Short"]].map(([k, l]) => <button key={k} className={dir === k ? "on" : ""} onClick={() => setDir(k)}>{l}</button>)}</div>
          <button className={`chip white${onlyQual ? " on" : ""}`} onClick={() => setOnlyQual(!onlyQual)}>Qualifying only</button>
          <button className={`chip white${onlyWl ? " on" : ""}`} onClick={() => setOnlyWl(!onlyWl)}>Watchlist</button>
          <div className="input-wrap" style={{ width: 220 }}><Icon name="search" size={15} /><input className="input sm" placeholder="Filter symbol, sector" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        </div>
      </div>

      {loading && !data ? <Loading h={520} /> : (
        <div className="stack" style={{ gap: 20 }}>
          {groups.map(([k, items]) => {
            const meta = KINDS.find((x) => x.key === k)!;
            return (
              <section key={k} className="card flush">
                <div className="row between" style={{ padding: "18px 20px 12px", gap: 16 }}>
                  <div>
                    <h3 style={{ fontSize: 18 }}>{meta.label} <span className="faint" style={{ fontWeight: 400 }}>{items.length}</span></h3>
                    <div className="label muted" style={{ marginTop: 2 }}>{meta.blurb(!!data?.live)}</div>
                  </div>
                  {k === "setup" && <span className="row label" style={{ gap: 6 }}><EvidenceBadge ev={data!.evidence.breakout} prefix="Breakouts" /><EvidenceBadge ev={data!.evidence.pullback} prefix="Pullbacks" /></span>}
                  {k === "screen" && <EvidenceBadge ev={data!.evidence.combo} prefix="Screens" />}
                  {(k === "trigger" || k === "catalyst" || k === "watch") && <EvidenceBadge ev={data!.evidence.untested} />}
                </div>
                <IdeaHead kind={k} />
                {items.slice(0, kind === "all" ? 12 : 400).map((i) => <IdeaRow key={i.id} i={i} risk={risk} onOpen={() => setOpen(i)} selected={open?.id === i.id} />)}
                {kind === "all" && items.length > 12 && (
                  <button className="dot-link" style={{ padding: "14px 20px" }} onClick={() => { setKind(k); window.scrollTo({ top: 0 }); }}><span>All {items.length} {meta.label.toLowerCase()}</span></button>
                )}
              </section>
            );
          })}
          {!groups.length && <div className="card empty"><h3>Nothing matches</h3><p className="label">Clear a filter, or check back when the session opens.</p></div>}
        </div>
      )}
      {open && <IdeaSheet i={open} risk={risk} ev={data?.evidence[open.evidence] || data?.evidence.untested} onClose={() => setOpen(null)} onCompany={() => nav(`/c/${open.symbol}`)} />}
    </main>
  );
}

const COLS = "minmax(180px, 1.1fr) 96px minmax(220px, 1.6fr) minmax(300px, 1.5fr) 120px";

function IdeaHead({ kind }: { kind: Idea["kind"] }) {
  const planHead = { setup: "Plan", watch: "Trigger", catalyst: "Source", trigger: "Level", screen: "Rank" }[kind];
  return (
    <div className="caps" style={{ display: "grid", gridTemplateColumns: COLS, gap: 16, padding: "8px 20px", borderTop: "1px solid var(--hairline)", borderBottom: "1px solid var(--hairline)", fontSize: 10 }}>
      <span>Stock</span><span>40 days</span><span>Signal</span><span>{planHead}</span><span style={{ textAlign: "right" }}>Price</span>
    </div>
  );
}

function IdeaRow({ i, risk, onOpen, selected }: { i: Idea; risk: number; onOpen: () => void; selected: boolean }) {
  return (
    <div onClick={onOpen} className="idea-row" style={{ display: "grid", gridTemplateColumns: COLS, gap: 16, alignItems: "center", padding: "12px 20px",
      borderBottom: "1px solid var(--hairline)", cursor: "pointer", background: selected ? "#eef0f4" : undefined }}>
      <div style={{ minWidth: 0 }}>
        <div className="row" style={{ gap: 4 }}><span className="sym">{i.symbol}</span><Star symbol={i.symbol} size={14} /></div>
        <div className="label muted ellipsis">{i.name}</div>
      </div>
      <div>{i.spark && i.spark.length > 1 ? <Spark values={i.spark} width={90} height={30} /> : <span className="faint label">–</span>}</div>
      <div style={{ minWidth: 0 }}>
        <div className="row" style={{ gap: 6, marginBottom: 2 }}>
          <span className={`badge ${i.direction === "long" ? "up" : i.direction === "short" ? "dn" : ""}`}>{i.title}</span>
          {i.kind === "setup" && (i.qualifying ? <span className="badge ink">Qualifying</span> : <span className="badge line" title={i.plan?.filter_failures.join("; ")}>{i.plan?.filter_label || "Below filter"}</span>)}
          {i.provisional && <span className="badge line" title="Uses today's live bar; final at the close">Live bar</span>}
        </div>
        <div className="label muted" style={{ lineHeight: 1.4, display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}>{i.detail}</div>
      </div>
      <PlanCell i={i} risk={risk} />
      <div style={{ textAlign: "right" }}>
        <div className="num sym">{num(i.ltp)}</div>
        <div className={`num label ${cls(i.chg)}`}>{pct(i.chg)}</div>
      </div>
    </div>
  );
}

function PlanCell({ i, risk }: { i: Idea; risk: number }) {
  const p = i.plan;
  if (p) {
    const qty = qtyFor(risk, p.entry, p.stop);
    return (
      <div className="plan-grid">
        <Mini k="Entry" v={num(p.entry)} />
        <Mini k="Stop" v={num(p.stop)} c="dn" />
        <Mini k="Target" v={num(p.targets[0]?.price)} c="up" />
        <Mini k="R:R" v={isNum(p.rr_net) ? p.rr_net.toFixed(2) : "–"} strong />
        <Mini k="Qty" v={qty != null ? qty.toLocaleString("en-IN") : "–"} />
      </div>
    );
  }
  if (i.kind === "watch" && isNum(i.trigger_level)) {
    const away = isNum(i.ltp) ? (i.trigger_level / i.ltp - 1) * 100 : null;
    return <div><div className="sym num">Above {num(i.trigger_level)}</div><div className="label muted">{away != null ? `${away.toFixed(1)}% away` : ""}</div></div>;
  }
  if (i.kind === "catalyst") return <div className="label"><div>{i.source}</div><div className="muted">{ago(i.published_at)} ago</div></div>;
  if (i.kind === "trigger") return <div className="label">{isNum(i.trigger_level) ? <div className="num sym">{num(i.trigger_level)}</div> : null}{isNum(i.value) ? <div className="muted num">{i.signal.startsWith("gap") ? pct(i.value, 1) : `${i.value.toFixed(1)}×`}</div> : null}</div>;
  if (i.kind === "screen") return <div className="row label" style={{ gap: 14 }}><span>Momentum <b className="num">{isNum(i.mom_pct) ? i.mom_pct.toFixed(0) : "–"}</b></span><span>Growth <b className="num">{isNum(i.rev_pct) ? i.rev_pct.toFixed(0) : "–"}</b></span><span className="faint">pctl</span></div>;
  return <span className="faint">–</span>;
}

function Mini({ k, v, c, strong }: { k: string; v: string; c?: string; strong?: boolean }) {
  return <div><div className="micro faint" style={{ textTransform: "uppercase", letterSpacing: .4 }}>{k}</div><div className={`num ${c || ""}`} style={{ fontSize: 13, fontWeight: strong ? 700 : 500 }}>{v}</div></div>;
}

export function EvidenceBadge({ ev, prefix }: { ev?: Evidence; prefix?: string }) {
  if (!ev) return null;
  const txt = ev.verdict === "edge" ? "Tested · edge" : ev.verdict === "no_edge" ? "Tested · no edge" : "Untested";
  return (
    <span className={`badge ${ev.verdict === "edge" ? "up" : ev.verdict === "no_edge" ? "" : "line"}`} title={ev.label} style={{ cursor: "help" }}>
      {prefix ? `${prefix}: ` : ""}{txt}
    </span>
  );
}

function IdeaSheet({ i, risk, ev, onClose, onCompany }: { i: Idea; risk: number; ev?: Evidence; onClose: () => void; onCompany: () => void }) {
  const nav = useNavigate();
  const p = i.plan;
  const qty = p ? qtyFor(risk, p.entry, p.stop) : null;
  const levels: Level[] = useMemo(() => {
    const out: Level[] = [];
    if (p) {
      if (isNum(p.entry)) out.push({ price: p.entry, label: "Entry", kind: "entry" });
      if (isNum(p.stop)) out.push({ price: p.stop, label: "Stop", kind: "stop" });
      p.targets.forEach((t, k) => out.push({ price: t.price, label: `T${k + 1}`, kind: "target" }));
    } else if (isNum(i.trigger_level)) out.push({ price: i.trigger_level, label: i.kind === "watch" ? "Trigger" : "Level", kind: "trigger" });
    return out;
  }, [i, p]);
  return (
    <Sheet title={<span className="row" style={{ gap: 10 }}>{i.symbol}<span className="faint" style={{ fontWeight: 400 }}>·</span>{i.title}</span>}
      sub={<span>{i.name}{i.industry ? ` · ${i.industry}` : ""}</span>} onClose={onClose} actions={<Star symbol={i.symbol} size={18} />}>
      <div className="card" style={{ padding: 14 }}>
        <div className="row between" style={{ marginBottom: 10 }}>
          <div className="row" style={{ gap: 10, alignItems: "baseline" }}>
            <span className="num" style={{ font: "600 24px var(--display)" }}>{num(i.ltp)}</span>
            <span className={`num sym ${cls(i.chg)}`}>{pct(i.chg)}</span>
            {i.live && <span className="label muted">live</span>}
          </div>
          {isNum(i.mcap) && <span className="label muted">M Cap {cr(i.mcap)}</span>}
        </div>
        <PriceChart symbol={i.symbol} height={280} levels={levels} defaultRange="6M" />
      </div>

      {p && (
        <div className="card">
          <div className="row between" style={{ marginBottom: 10 }}>
            <span className="caps">Trade plan</span>
            {i.qualifying ? <span className="badge ink">Qualifying</span> : <span className="badge line">{p.filter_label || "Below filter"}</span>}
          </div>
          <div className="stats">
            <div className="stat"><span className="k">Entry</span><span className="v">{num(p.entry)}</span></div>
            <div className="stat"><span className="k">Stop</span><span className="v dn">{num(p.stop)} <span className="label faint">{isNum(p.downside_pct) ? `−${p.downside_pct.toFixed(1)}%` : ""}</span></span></div>
            {p.targets.map((t, k) => (
              <div key={k} className="stat"><span className="k">Target {k + 1}</span><span className="v up">{num(t.price)} <span className="label faint">{t.method.replace(/_/g, " ")}</span></span></div>
            ))}
            <div className="stat"><span className="k">R:R net / gross</span><span className="v">{isNum(p.rr_net) ? p.rr_net.toFixed(2) : "–"} / {isNum(p.rr_gross) ? p.rr_gross.toFixed(2) : "–"}</span></div>
            <div className="stat"><span className="k">Upside to T1</span><span className="v up">{isNum(p.upside_pct) ? `+${p.upside_pct.toFixed(1)}%` : "–"}</span></div>
            <div className="stat"><span className="k">Quantity</span><span className="v">{qty != null ? qty.toLocaleString("en-IN") : "–"}</span></div>
            <div className="stat"><span className="k">Position</span><span className="v">{qty != null && isNum(p.entry) ? `₹${Math.round(qty * p.entry).toLocaleString("en-IN")}` : "–"}</span></div>
          </div>
          <div className="label muted" style={{ marginTop: 10 }}>Quantity risks ₹{risk.toLocaleString("en-IN")} between entry and stop, before costs and gaps.</div>
          {p.filter_failures.length > 0 && <div className="label" style={{ marginTop: 8 }}>Below the research filter: {p.filter_failures.join("; ")}.</div>}
        </div>
      )}

      {(p?.rationale?.length || i.detail) && (
        <div className="card">
          <div className="caps" style={{ marginBottom: 6 }}>Why it is here</div>
          {p ? <ul style={{ margin: 0, paddingLeft: 18 }}>{p.rationale.map((r) => <li key={r} style={{ marginBottom: 4 }}>{r}</li>)}</ul> : <p style={{ margin: 0 }}>{i.detail}</p>}
          {i.url && <a className="dot-link" style={{ marginTop: 10 }} href={i.url} target="_blank" rel="noreferrer"><span>Open the source</span><Icon name="external" size={13} /></a>}
        </div>
      )}

      {p && p.failure_modes.length > 0 && (
        <div className="card">
          <div className="caps" style={{ marginBottom: 6 }}>What breaks it</div>
          <ul style={{ margin: 0, paddingLeft: 18 }} className="label">{p.failure_modes.map((r) => <li key={r} style={{ marginBottom: 4 }}>{r}</li>)}</ul>
        </div>
      )}

      {ev && (
        <div className="card">
          <div className="row between" style={{ marginBottom: 6 }}><span className="caps">Evidence for this kind of signal</span><EvidenceBadge ev={ev} /></div>
          <p className="label" style={{ margin: 0 }}>{ev.label}</p>
          {ev.link && <a className="dot-link" style={{ marginTop: 8 }} href={ev.link}><span>See the test</span></a>}
        </div>
      )}

      <div className="row">
        <button className="btn sm" onClick={onCompany}>Open company</button>
        <button className="btn outline sm" onClick={() => nav(`/graph/NSE:${i.symbol}`)}><Icon name="graph" size={15} /> Ecosystem</button>
      </div>
    </Sheet>
  );
}

function fmtDay(d: string | null | undefined) {
  return d ? new Date(d).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" }) : "–";
}
