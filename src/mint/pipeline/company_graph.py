"""Company ecosystem graph builder (ADR 0009).

Per focus company:
  1. Gather grounded inputs (short read): name, symbol, NSE industry, latest filed segment mix, same-industry peers,
     recent non-routine announcements (untrusted text).
  2. AI `company_graph` task with no DB connection held (run_task(con=None) opens short ones for cache + log).
  3. Deterministic resolution + canonicalisation (graph/resolve.py), then one short write transaction:
     withdraw this focus's previous company-graph evidence, upsert entities, merge edges (corroboration), merge
     aliases onto the focus entity, record a build marker in `entities.attrs.graph_builds`.
All edges are `hypothesis` with created_by `ai:<provider>/<model>/company_graph.<version>`; nothing is promoted.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable

from mint.ai.provider import AIError, AIProvider
from mint.ai.service import provider_from_config, run_task
from mint.ai.tasks import TASKS, usable_links
from mint.graph import store as graph
from mint.graph.query import built
from mint.graph.resolve import GraphPlan, SecurityMaster, plan_company_graph
from mint.storage.db import connect

TASK = "company_graph"
CREATED_BY_LIKE = "ai:%/company_graph.%"  # any model / version: a rebuild supersedes older builds of the same focus
MIN_TIMEOUT_S = 300                       # long structured output; config default (180 s) is tuned for short tasks


def task_version() -> str:
    return f"{TASK}.{TASKS[TASK].version}"


def _crore(v: float) -> str:
    return f"{v / 1e7:,.0f}"


def gather_inputs(con, instrument_id: str, n_announcements: int = 40, n_peers: int = 60) -> dict:
    row = con.execute("SELECT symbol, name, industry FROM instruments WHERE instrument_id = ?", [instrument_id]).fetchone()
    if row is None:
        raise KeyError(f"{instrument_id} not in instruments")
    symbol, name, industry = row
    seg = con.execute(
        "WITH f AS (SELECT DISTINCT filing_id, period_end, basis, disseminated_at, basis = 'consolidated' AS cons "
        "FROM filed_segments WHERE instrument_id = ? ORDER BY period_end DESC, cons DESC, disseminated_at DESC LIMIT 1) "
        "SELECT s.segment, s.revenue, f.basis, f.period_end FROM filed_segments s JOIN f USING (filing_id) "
        "ORDER BY s.revenue DESC NULLS LAST", [instrument_id]).fetchall()
    if seg:
        pos = sum(r[1] for r in seg if r[1] and r[1] > 0)
        lines = [f"- {s}: revenue Rs {_crore(rev)} crore ({rev / pos * 100:.0f}% of reported segment revenue)"
                 if rev is not None and rev > 0 and pos else f"- {s}: revenue not reported" for s, rev, _, _ in seg]
        segments, basis, period = "\n".join(lines), seg[0][2] or "basis unknown", str(seg[0][3])
    else:
        segments, basis, period = "- (no segment disclosure in our filings data)", "n/a", "n/a"
    peers = con.execute(
        "SELECT i.name, i.symbol FROM instruments i LEFT JOIN ("
        "  SELECT instrument_id, arg_max(TRY_CAST(json_extract_string(payload, '$.fundamentals.market_cap') AS DOUBLE),"
        "  computed_at) AS mcap FROM analysis_snapshots GROUP BY 1) a USING (instrument_id) "
        "WHERE i.industry = ? AND i.instrument_id <> ? ORDER BY a.mcap DESC NULLS LAST, i.symbol LIMIT ?",
        [industry, instrument_id, n_peers]).fetchall() if industry else []
    anns = con.execute(
        "SELECT CAST(disseminated_at AS DATE), subject, body FROM announcements WHERE instrument_id = ? "
        "AND coalesce(materiality, '') <> 'routine' ORDER BY disseminated_at DESC LIMIT ?",
        [instrument_id, n_announcements]).fetchall()
    ann_text = "\n".join(f"- {d} | {(s or '').strip()} | {' '.join((b or '').split())[:220]}" for d, s, b in anns)
    return {"instrument_id": instrument_id, "company_name": name, "symbol": symbol, "industry": industry or "unknown",
            "segments": segments, "segment_basis": basis, "segment_period": period,
            "peers": "\n".join(f"- {n} ({s})" for n, s in peers) or "- (none)",
            "announcements": ann_text or "- (none in our data)"}


def _provider(provider: AIProvider | None) -> AIProvider:
    p = provider or provider_from_config()
    if hasattr(p, "timeout") and isinstance(getattr(p, "timeout"), (int, float)):
        p.timeout = max(p.timeout, MIN_TIMEOUT_S)
    return p


def run_ai(inputs: dict, provider: AIProvider | None = None, use_cache: bool = True,
           retries: int = 1) -> tuple[dict, dict]:
    """The AI call, holding no DB connection while the provider runs. A rejected (degenerate / invalid) output is
    retried once; both attempts are logged in ai_calls with their cost."""
    prompt_inputs = {k: v for k, v in inputs.items() if k != "instrument_id"}
    prov = _provider(provider)
    for attempt in range(retries + 1):
        try:
            return run_task(None, TASK, prompt_inputs, provider=prov, use_cache=use_cache)
        except AIError as e:
            if e.kind != "invalid_output" or attempt == retries:
                raise
    raise AssertionError("unreachable")


def created_by_for(meta: dict) -> str:
    return f"ai:{meta['provider']}/{meta.get('model')}/{TASK}.{meta['prompt_version']}"


def apply_plan(con, plan: GraphPlan, meta: dict) -> dict:
    """One focus's write: withdraw its previous evidence, then upsert entities and merge edges."""
    con.execute("BEGIN TRANSACTION")
    try:
        withdrawn = graph.remove_evidence(con, f"focus:{plan.focus_id}", CREATED_BY_LIKE)
        for e in plan.entities:
            (graph.upsert_entity if e.mode == "upsert" else graph.ensure_entity)(con, e.entity_id, e.entity_type,
                                                                                  e.name, e.attrs)
        for rel in plan.relationships:
            graph.merge_relationship(con, rel)
        graph.prune_orphan_orgs(con)
        attrs = graph.entity_attrs(con, plan.focus_id)
        old_builds = attrs.get("graph_builds") or {}
        # aliases contributed by earlier company-graph builds are superseded; aliases from other sources are kept
        superseded = {a for k, b in old_builds.items() if k.startswith(f"{TASK}.") for a in (b.get("aliases") or [])}
        aliases = list(dict.fromkeys([*(a for a in (attrs.get("aliases") or []) if a not in superseded),
                                      *plan.aliases]))
        builds = {k: v for k, v in old_builds.items() if not k.startswith(f"{TASK}.")}
        builds[f"{TASK}.{meta['prompt_version']}"] = {
            "aliases": plan.aliases,
            "built_at": datetime.now(timezone.utc).isoformat(), "created_by": plan.created_by,
            "edges": plan.stats["edges"], "units": plan.stats["units"], "listed_claimed": plan.stats["listed_claimed"],
            "listed_matched": plan.stats["listed_matched"], "data_gaps": plan.stats["data_gaps"][:10],
            "cost_usd": meta.get("cost_usd"), "cached": meta.get("cached", False)}
        name = con.execute("SELECT name, entity_type FROM entities WHERE entity_id = ?", [plan.focus_id]).fetchone()
        graph.upsert_entity(con, plan.focus_id, name[1] if name else "company", name[0] if name else plan.focus_id,
                            {"aliases": aliases, "graph_builds": builds})
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return withdrawn


def build_one(instrument_id: str, provider: AIProvider | None = None, use_cache: bool = True) -> dict:
    """Single company, end to end (gather -> AI -> resolve -> write) with short connections."""
    with connect(read_only=False) as con:
        inputs = gather_inputs(con, instrument_id)
    out, meta = run_ai(inputs, provider, use_cache)
    return write_result(instrument_id, inputs["company_name"], out, meta)


WRITE_WAIT_S = 180  # a paid AI result must outlast another process's brief lock (web server, analyze)


def write_result(instrument_id: str, name: str, out: dict, meta: dict) -> dict:
    created_by = created_by_for(meta)
    links = out.get("links") or []
    kept = usable_links(links, name)
    out = {**out, "links": kept}
    with connect(wait_seconds=WRITE_WAIT_S) as con:
        master = SecurityMaster.from_db(con)
        plan = plan_company_graph(instrument_id, name, out, master, created_by)
        withdrawn = apply_plan(con, plan, meta)
    return {**plan.stats, "dropped_placeholders": len(links) - len(kept), "withdrawn": withdrawn,
            "created_by": created_by, "meta": meta}


# ------------------------------------------------------------------ batch
def select_focus(con, symbols: list[str] | None, index: str | None, limit: int | None) -> tuple[list[str], list[str]]:
    """Instrument ids ordered by latest market cap desc. Returns (ids, notes) - notes explain renamed/unknown symbols."""
    notes: list[str] = []
    renamed = dict(con.execute("SELECT old_symbol, new_symbol FROM symbol_changes ORDER BY change_date").fetchall())
    mcap_sql = ("SELECT i.instrument_id, i.symbol FROM instruments i LEFT JOIN (SELECT instrument_id, "
                "arg_max(TRY_CAST(json_extract_string(payload, '$.fundamentals.market_cap') AS DOUBLE), computed_at) "
                "AS mcap FROM analysis_snapshots GROUP BY 1) a USING (instrument_id) {where} "
                "ORDER BY a.mcap DESC NULLS LAST, i.symbol")
    if symbols:
        wanted = []
        for s in symbols:
            s = s.strip().upper()
            cur = s
            while cur in renamed and renamed[cur] != cur:
                cur = renamed[cur]
            if cur != s:
                notes.append(f"{s} is now {cur} (NSE symbol change)")
            wanted.append(cur)
        rows = con.execute(mcap_sql.format(where="WHERE i.symbol IN (SELECT unnest(?))"), [wanted]).fetchall()
        found = {r[1] for r in rows}
        notes += [f"{s}: not in instruments, skipped" for s in wanted if s not in found]
        ids = [r[0] for r in rows]
    elif index:
        ids = [r[0] for r in con.execute(mcap_sql.format(
            where="WHERE i.instrument_id IN (SELECT instrument_id FROM index_membership WHERE index_name = ?)"),
            [index]).fetchall()]
    else:
        ids = [r[0] for r in con.execute(mcap_sql.format(where="")).fetchall()]
    # NSE lists temporary "DUMMY<SYMBOL>" instruments in index files around demergers; they are not companies
    dummies = [i for i in ids if is_dummy_instrument(i)]
    if dummies:
        notes.append(f"skipping demerger placeholder instruments (not companies): {', '.join(d[4:] for d in dummies)}")
        ids = [i for i in ids if not is_dummy_instrument(i)]
    return (ids[:limit] if limit else ids), notes


def is_dummy_instrument(instrument_id: str) -> bool:
    return instrument_id.split(":", 1)[-1].upper().startswith("DUMMY")


def build_batch(symbols: list[str] | None = None, index: str | None = None, limit: int | None = None,
                workers: int = 3, force: bool = False, dry_run: bool = False, provider: AIProvider | None = None,
                echo: Callable[[str], None] = print) -> dict:
    with connect(wait_seconds=WRITE_WAIT_S) as con:
        ids, notes = select_focus(con, symbols, index, limit)
        done = built(con)
        todo = [i for i in ids if force or i not in done]
        inputs = {i: gather_inputs(con, i) for i in todo}
    for n in notes:
        echo(f"  note: {n}")
    skipped = [i for i in ids if i not in todo]
    if skipped:
        echo(f"  skipping {len(skipped)} already built with {task_version()} (use --force): "
             f"{', '.join(s[4:] for s in skipped[:20])}")
    if dry_run:
        for i in todo:
            p = TASKS[TASK].render({k: v for k, v in inputs[i].items() if k != "instrument_id"})
            echo(f"  would build {i:<18} prompt {len(p):>6} chars")
        return {"planned": todo, "skipped": skipped, "notes": notes}
    prov = _provider(provider)
    results, errors = [], []
    started = time.monotonic()

    def call(i: str):
        t0 = time.monotonic()
        out, meta = run_ai(inputs[i], prov)
        return out, meta, time.monotonic() - t0

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [(i, pool.submit(call, i)) for i in todo]
        for i, fut in futures:  # write serially, in market-cap order, so resolution is deterministic
            try:
                out, meta, secs = fut.result()
                st = write_result(i, inputs[i]["company_name"], out, meta)
            except (AIError, Exception) as e:  # one failure never aborts the batch
                errors.append({"instrument_id": i, "error": f"{type(e).__name__}: {e}"[:300]})
                echo(f"  ! {i}: {errors[-1]['error']}")
                continue
            rate = f"{st['listed_matched']}/{st['listed_claimed']}" if st["listed_claimed"] else "-"
            cost = meta.get("cost_usd")
            echo(f"  {i:<18} links {st['links']:>3}  edges {st['edges']:>3}  units {st['units']:>2}  "
                 f"listed resolved {rate:>6}  {'cached' if meta.get('cached') else f'${cost or 0:.3f}'}  {secs:5.0f}s"
                 + (f"  unresolved: {', '.join(st['unresolved_listed'][:4])}" if st["unresolved_listed"] else ""))
            results.append({"instrument_id": i, "seconds": round(secs, 1), **st})
    lc = sum(r["listed_claimed"] for r in results)
    lm = sum(r["listed_matched"] for r in results)
    cost = sum((r["meta"].get("cost_usd") or 0) for r in results)
    summary = {"built": len(results), "errors": errors, "skipped": skipped, "links": sum(r["links"] for r in results),
               "listed_resolution": f"{lm}/{lc}" if lc else "-", "cost_usd": round(cost, 4),
               "wall_seconds": round(time.monotonic() - started, 1), "results": results}
    echo(f"built {len(results)}/{len(todo)}; links {summary['links']}; listed resolved {summary['listed_resolution']}; "
         f"cost ${cost:.3f}; {summary['wall_seconds']:.0f}s wall; errors {len(errors)}")
    return summary
