"""Company research note: deterministic facts (with IDs) -> AI thesis review that must cite those IDs.

The fact list is built only from computed, sourced values; the AI cannot add numbers. Citations to unknown
fact IDs fail validation (ai/tasks._check_citations)."""

from __future__ import annotations

from mint.ai.provider import AIProvider
from mint.ai.service import run_task
from mint.storage import repo
from mint.storage.db import connect


def _fmt(v, unit: str = "") -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:,.2f}{unit}"
    return f"{v}{unit}"


def build_facts(a: dict) -> list[tuple[str, str]]:
    facts: list[tuple[str, str]] = []
    p, t, plan = a.get("price") or {}, a.get("technicals") or {}, a.get("plan") or {}
    facts += [("P1", f"Close {_fmt(p.get('close'))} INR on {a.get('as_of')} (Yahoo, split-adjusted)"),
              ("P2", f"Returns: 1M {_fmt(p.get('ret_1m_pct'), '%')}, 3M {_fmt(p.get('ret_3m_pct'), '%')}, "
                     f"6M {_fmt(p.get('ret_6m_pct'), '%')}; {_fmt(p.get('pct_from_52w_high'), '%')} from 52-week high"),
              ("T1", f"Trend {t.get('trend')}; SMA50 {_fmt(t.get('sma50'))}, SMA200 {_fmt(t.get('sma200'))}; "
                     f"RSI14 {_fmt(t.get('rsi14'))}; ATR14 {_fmt(t.get('atr_pct'), '%')} of price"),
              ("T2", f"6-month return vs NIFTY 50: {_fmt((t.get('rs_126') or 0) * 100 if t.get('rs_126') is not None else None, ' pp')}"),
              ("S1", f"Setup: {plan.get('setup')} status {plan.get('status')}; entry {_fmt(plan.get('entry'))}, "
                     f"stop {_fmt(plan.get('stop'))}, targets {[x['price'] for x in plan.get('targets', [])]} "
                     f"({[x['method'] for x in plan.get('targets', [])]}); net R:R {_fmt(plan.get('reward_risk_net'))}; "
                     f"filter failures: {plan.get('filter_failures') or 'none'}")]
    f = a.get("fundamentals") or {}
    for i, (k, m) in enumerate(sorted((f.get("ratios") or {}).items()), 1):
        val = _fmt(m.get("value")) if m.get("value") is not None else f"unavailable ({m.get('reason')})"
        facts.append((f"F{i}", f"{k} = {val} {m.get('unit') or ''} [{m.get('period') or ''}]"))
    for i, (k, m) in enumerate(sorted((f.get("momentum") or {}).items()), 1):
        val = _fmt(m.get("value")) if m.get("value") is not None else f"unavailable ({m.get('reason')})"
        facts.append((f"M{i}", f"{k} = {val} {m.get('unit') or ''} [{m.get('period') or ''}]"))
    e = a.get("earnings") or {}
    if e.get("last"):
        facts.append(("E1", f"Last results {e['last']['time']}: EPS {e['last']['eps_reported']} vs estimate "
                            f"{e['last']['eps_estimate']} (surprise {_fmt(e['last']['surprise_pct'], '%')})"))
    if e.get("next"):
        facts.append(("E2", f"Next results expected {e['next']['time']}"))
    sc = a.get("score") or {}
    facts.append(("C1", f"Composite research score {sc.get('total')} (coverage {sc.get('coverage')})"))
    return facts


def thesis_review(instrument_id: str, provider: AIProvider | None = None) -> dict:
    with connect() as con:
        analyses = {x["instrument_id"]: x for x in repo.latest_analyses(con)}
        if instrument_id not in analyses:
            raise KeyError(f"no analysis for {instrument_id}; run `mint analyze` first")
        a = analyses[instrument_id]["payload"]
        ann = repo.announcements(con, instrument_id, limit=15, min_materiality="medium")
        facts = build_facts(a)
        ann_facts = [(f"A{n}", f"{r.disseminated_at:%Y-%m-%d} [{r.category}] {r.subject}: {str(r.body)[:200]}")
                     for n, r in enumerate(ann.itertuples(), 1)]
        ann_text = "\n".join(f"[{fid}] {text}" for fid, text in ann_facts) or "- none in the ingested window"
        out, meta = run_task(con, "thesis_review", {
            "company": a["name"], "symbol": a["symbol"],
            "facts": "\n".join(f"[{fid}] {text}" for fid, text in facts),
            "announcements": ann_text, "_fact_ids": [fid for fid, _ in facts + ann_facts]}, provider=provider)
    return {"instrument_id": instrument_id, "facts": facts + ann_facts, "review": out, "ai_meta": meta}
