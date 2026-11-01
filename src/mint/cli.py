"""`mint` command-line interface: the research commands and the scheduler-friendly entry points."""

from __future__ import annotations

import json
from typing import Optional

import typer

app = typer.Typer(add_completion=False, help="MINT - local market intelligence & swing research (NSE)")


def _pct(v) -> str:
    return "   n/a" if v is None else f"{v:+6.1f}"


@app.command()
def init() -> None:
    """Create the local database (data/mint.duckdb)."""
    from mint.storage.db import init_db
    typer.echo(f"database ready: {init_db()}")


@app.command()
def ingest(index: Optional[str] = typer.Option(None, help="Index universe, default from config"),
           limit: Optional[int] = typer.Option(None, help="Only the first N constituents"),
           symbols: Optional[str] = typer.Option(None, help="Comma-separated NSE symbols"),
           no_fundamentals: bool = False, announcement_days: int = 120, bhav_sessions: int = 5,
           period: Optional[str] = typer.Option(None, help="Price history period (yfinance), default from config")) -> None:
    """Fetch universe, prices, fundamentals, announcements; cross-check against NSE bhavcopy."""
    from mint.pipeline.ingest import run_ingest
    rep = run_ingest(index, limit, symbols.split(",") if symbols else None, not no_fundamentals,
                     announcement_days, bhav_sessions, echo=typer.echo, period=period)
    typer.echo(f"\nrun {rep.run_id}: {rep.status}; universe {rep.universe_source}; prices {rep.prices_ok}/{rep.instruments}; "
               f"fundamentals {rep.fundamentals_ok}; announcements {rep.announcements}; bhavcopy {rep.bhav_sessions}")
    for f in rep.failures[:20]:
        typer.echo(f"  ! {f}")


@app.command("ingest-earnings")
def ingest_earnings(index: Optional[str] = None, limit: int = 60) -> None:
    """Fetch long earnings-date history (EPS estimate, actual, surprise) for the universe."""
    from mint.pipeline.ingest import run_earnings_ingest
    rows, failures = run_earnings_ingest(index, limit, echo=None)
    typer.echo(f"earnings rows upserted: {rows}; failures: {len(failures)}")
    for f in failures[:20]:
        typer.echo(f"  ! {f}")


@app.command("ingest-results")
def ingest_results(index: Optional[str] = None, since: str = "2017-04-01",
                   symbols: Optional[str] = typer.Option(None, help="Comma-separated NSE symbols"),
                   lists_only: bool = typer.Option(False, help="Only record filing metadata + dissemination times"),
                   exclude_index: Optional[str] = typer.Option(None, help="Skip members of this index"),
                   workers: int = typer.Option(1, help="Parallel XBRL downloads (share one rate limit)")) -> None:
    """NSE quarterly results XBRL (point-in-time, exchange dissemination timestamps). First run ~1 h for 100 stocks."""
    from datetime import date as _date
    from mint.pipeline.ingest import run_results_ingest
    st = run_results_ingest(index, _date.fromisoformat(since), symbols.split(",") if symbols else None, echo=typer.echo,
                            lists_only=lists_only, exclude_index=exclude_index, workers=workers)
    typer.echo({k: v for k, v in st.items() if k != "failures"})
    for f in st["failures"][:20]:
        typer.echo(f"  ! {f}")


@app.command("ingest-market")
def ingest_market(since: str = "2016-06-01", workers: int = 4) -> None:
    """Full-market NSE EQ bhavcopy history + corporate actions + symbol changes (survivorship-safe universe)."""
    from datetime import date as _date
    from mint.pipeline.ingest import run_market_history_ingest
    typer.echo(run_market_history_ingest(_date.fromisoformat(since), workers=workers, echo=typer.echo))


@app.command("ingest-master")
def ingest_master() -> None:
    """Securities master: every NSE-listed equity (EQUITY_L.csv) into `securities` (used for news tagging)."""
    from mint.pipeline.ingest import run_master_ingest
    typer.echo(run_master_ingest(echo=typer.echo))


@app.command()
def live(once: bool = typer.Option(False, "--once", help="One poll cycle, print counts, exit"),
         verbose: bool = typer.Option(False, "--verbose", "-v", help="Print each new headline")) -> None:
    """Live data hub: NSE filings, news headlines, quotes and indices into data/live.duckdb (Ctrl-C to stop)."""
    import logging
    from mint.live.hub import LiveHub
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    hub = LiveHub()
    if once:
        for name, res in hub.poll_once().items():
            feeds = res.pop("feeds", None)
            typer.echo(f"{name:<8} {res}")
            for fid, st in (feeds or {}).items():
                typer.echo(f"    {fid:<18} {'ok' if st.get('ok') else 'FAIL'} items={st.get('items')}"
                           + (f" error={st.get('error')}" if st.get("error") else ""))
        typer.echo(f"store: {hub.store.counts()}  market_open={hub.is_market_open()} status={hub.status()['market_status']}")
        return
    q = hub.subscribe()
    hub.start()
    typer.echo(f"live hub running ({hub.store.path}); Ctrl-C to stop")
    try:
        while True:
            ev = q.get()
            if ev["type"] == "news":
                typer.echo(f"news +{len(ev['items'])}")
                if verbose:
                    for it in ev["items"]:
                        typer.echo(f"  [{it['source']}] {it['title'][:110]} {it['symbols'] or ''}")
            elif ev["type"] in ("quotes", "indices"):
                typer.echo(f"{ev['type']} {ev.get('count')} as of {ev.get('as_of')}")
    except KeyboardInterrupt:
        pass
    finally:
        hub.stop()


@app.command()
def analyze(index: Optional[str] = None) -> None:
    """Compute technicals, fundamentals, setups and scores for the universe."""
    from mint.pipeline.analyze import run_analysis
    res = run_analysis(index)
    counts: dict[str, int] = {}
    for r in res:
        counts[r.get("status")] = counts.get(r.get("status"), 0) + 1
    typer.echo(f"analysed {len(res)} instruments: {counts}")


@app.command()
def opportunities(all: bool = typer.Option(False, "--all", help="Include no-setup rows")) -> None:
    """Ranked research shortlist from the latest analysis."""
    from mint.storage import repo
    from mint.storage.db import connect
    with connect(read_only=True) as con:
        rows = [a["payload"] for a in repo.latest_analyses(con)]
    order = {"qualifying": 0, "below_threshold": 1, "no_setup": 2, "incomplete": 3}
    rows.sort(key=lambda r: (order.get(r.get("status"), 9), -((r.get("score") or {}).get("total") or 0)))
    typer.echo("R:R = reward/risk after estimated costs. Research filter only - not a recommendation.\n")
    typer.echo(f"{'SYMBOL':<12}{'STATUS':<17}{'SETUP':<10}{'SCORE':>6}{'COV':>5}{'CLOSE':>10}{'ENTRY':>10}{'STOP':>10}"
               f"{'TARGET':>10}{'R:R':>6}  NOTES")
    for r in rows:
        if not all and r.get("status") in ("no_setup", "incomplete"):
            continue
        p, sc = r.get("plan") or {}, r.get("score") or {}
        tgt = (p.get("targets") or [{}])[0].get("price")
        f = lambda v, w=10: f"{v:>{w}.2f}" if isinstance(v, (int, float)) else f"{'-':>{w}}"
        notes = "; ".join(p.get("filter_failures") or [])[:60]
        typer.echo(f"{r['symbol']:<12}{r.get('status', ''):<17}{p.get('setup', ''):<10}{f(sc.get('total'), 6)}"
                   f"{f(sc.get('coverage'), 5)}{f((r.get('price') or {}).get('close'))}{f(p.get('entry'))}{f(p.get('stop'))}"
                   f"{f(tgt)}{f(p.get('reward_risk_net'), 6)}  {notes}")


@app.command()
def company(symbol: str, as_json: bool = typer.Option(False, "--json")) -> None:
    """Latest analysis for one company."""
    from mint.storage import repo
    from mint.storage.db import connect
    with connect(read_only=True) as con:
        rows = {a["payload"]["symbol"]: a["payload"] for a in repo.latest_analyses(con)}
    a = rows.get(symbol.upper())
    if a is None:
        raise typer.BadParameter(f"{symbol} not analysed")
    if as_json:
        typer.echo(json.dumps(a, indent=2, default=str))
        return
    p, t, plan = a["price"], a["technicals"], a["plan"]
    typer.echo(f"{a['name']} ({a['symbol']}) - {a['industry']} - as of {a['as_of']}")
    typer.echo(f"close {p['close']:.2f}  1M {_pct(p['ret_1m_pct'])}%  3M {_pct(p['ret_3m_pct'])}%  trend {t['trend']}  "
               f"RSI {t['rsi14'] or 0:.0f}")
    typer.echo(f"setup {plan['setup']} [{plan['status']}] entry {plan.get('entry')} stop {plan.get('stop')} "
               f"targets {[x['price'] for x in plan.get('targets', [])]} net R:R {plan.get('reward_risk_net')}")
    for line in plan.get("rationale", []) + [f"filter: {x}" for x in plan.get("filter_failures", [])]:
        typer.echo(f"  - {line}")
    typer.echo("ratios:")
    for k, m in a["fundamentals"]["ratios"].items():
        v = f"{m['value']:.2f}" if m["value"] is not None else f"n/a ({m['reason']})"
        typer.echo(f"  {k:<18} {v}  {m.get('period') or ''}")
    sc = a["score"]
    typer.echo(f"score {sc['total']} (coverage {sc['coverage']:.0%})")
    for c in sc["components"]:
        typer.echo(f"  {c['name']:<22} {c['score'] if c['score'] is not None else '-':>6}  {c['explanation']}")


@app.command()
def discover(event: str, source: str = "user") -> None:
    """Event-to-stock discovery: AI maps the event to industries, graph finds exposed companies."""
    from mint.pipeline.discover import discover as run
    res = run(event, source=source)
    an = res["analysis"]
    typer.echo(f"[{an['event_type']}] {an['summary']}\nnovelty: {an['novelty_assessment']}\n")
    for i in res["industries"]:
        typer.echo(f"  {i['direction']:<9} {i['industry']:<38} conf {i['confidence']:.2f} {i['exposure']:<8} "
                   f"{i['horizon']:<8} {'graph' if i['in_graph'] else 'NEW segment'} - {i['mechanism'][:90]}")
    typer.echo("\ncandidates (hypotheses, not recommendations):")
    for c in res["candidates"][:25]:
        typer.echo(f"  {c['instrument_id']:<16} {c['direction']:<9} path-conf {c['path_confidence']:.2f} "
                   f"setup {c['setup_status'] or '-':<16} score {c['score'] or '-'}  R:R {c['rr_net'] or '-'}")
    for g in res["gaps"]:
        typer.echo(f"  gap: {g}")
    typer.echo(f"\nuncertainties: {an['key_uncertainties']}\nevidence needed: {an['evidence_needed']}\n"
               f"AI: {res['ai_meta']}")


@app.command()
def research(symbol: str) -> None:
    """AI thesis review grounded in computed facts (each point cites fact IDs)."""
    from mint.pipeline.research import thesis_review
    res = thesis_review(f"NSE:{symbol.upper()}")
    rv = res["review"]
    typer.echo(f"stance: {rv['stance']} (confidence {rv['confidence']:.2f})\n{rv['thesis']}\n")
    for title, pts in (("supporting", rv["supporting"]), ("risks", rv["risks"])):
        typer.echo(f"{title}:")
        for p in pts:
            typer.echo(f"  - {p['point']} {p['fact_ids']}")
    typer.echo(f"invalidation: {rv['invalidation_conditions']}\nmissing data: {rv['missing_data']}\nAI: {res['ai_meta']}")


@app.command()
def backtest(index: Optional[str] = None, max_hold: int = 40, entry: str = "next_open", baseline_samples: int = 5,
             seed: int = 7, start: Optional[str] = None, end: Optional[str] = None,
             cost_free: bool = typer.Option(False, help="Diagnostic only: zero costs and slippage"),
             no_save: bool = typer.Option(False, help="Do not persist the run")) -> None:
    """Event-study backtest of the live setup rules vs same-date random and uptrend controls."""
    from mint.backtest.runner import run_backtest
    res = run_backtest(index, max_hold, entry, baseline_samples, seed, start, end, echo=None,
                       persist=not no_save, cost_free=cost_free)
    s = res["summary"]
    typer.echo(f"run {res['run_id']}  entry={entry} max_hold={max_hold} cost_free={cost_free}  data {res['fingerprint']}")
    typer.echo(f"splits {s['split_bounds']}\nNIFTY 50 % {s['benchmark']}\n")
    f = lambda x, p=2: "   -" if x is None or x != x else f"{x:+.{p}f}"
    typer.echo(f"{'SETUP':9}{'STREAM':11}{'SPLIT':11}{'N':>5}{'WIN%':>6}{'E[R]':>7}{'95% CI':>17}{'PF':>6}"
               f"{'RAND':>7}{'UPTR':>7}  EDGE vs UPTREND [95% CI]")
    for r in s["rows"]:
        sg, u = r["signal"], r["uptrend_same_date"]
        if not sg.get("n"):
            continue
        e = r["edge_vs_uptrend_same_date"]
        typer.echo(f"{r['setup']:9}{r['stream']:11}{r['split']:11}{sg['n']:>5}{sg['win_rate'] * 100:>6.1f}"
                   f"{f(sg['expectancy_r']):>7}  [{f(sg['expectancy_ci95'][0])},{f(sg['expectancy_ci95'][1])}]"
                   f"{f(sg.get('profit_factor')):>6}{f(r['random_same_date'].get('expectancy_r')):>7}"
                   f"{f(u.get('expectancy_r')):>7}  {f(e[0])} [{f(e[1])},{f(e[2])}]")
    typer.echo("\nCaveats:\n" + "\n".join(f"  - {c}" for c in s["caveats"]))


@app.command()
def hypotheses(index: Optional[str] = None, no_save: bool = False,
               registry: str = typer.Option("iteration3", help="iteration3 | iteration4")) -> None:
    """Run a pre-registered hypothesis registry (docs/hypotheses.md): choose on train, report validation/test."""
    from mint.backtest.hypothesis_runner import run_hypotheses
    run = run_hypotheses(index, echo=typer.echo, persist=not no_save, registry=registry)
    _print_run(run)


def _print_run(run: dict) -> None:
    typer.echo(f"\nrun {run['run_id']}  registry commit {run['registry_commit']}  splits {run['bounds']}  panel {run['panel']}")
    f = lambda x, p=2: "   -" if x is None or x != x else f"{x:+.{p}f}"
    for name, h in run["results"].items():
        ch = next((c for c in h["configs"] if c["config"] == h["chosen"]), None)
        typer.echo(f"\n{name}: chosen {h['chosen']} -> {h['verdict'].upper()}")
        if ch is None:
            typer.echo(f"  {h.get('note', '')}")
            continue
        for s in (("all",) if h.get("verdict_rule") == "confirmatory" else ()) + ("train", "validation", "test"):
            st = ch["splits"].get(s, {})
            ci = st.get("ci95_pct") or [None, None]
            typer.echo(f"  {s:<11} n={st.get('n', 0):>5}  excess {f(st.get('mean_excess_pct'))}%  "
                       f"[{f(ci[0])}, {f(ci[1])}]  t={f(st.get('t_stat'))}  hit {f((st.get('hit_rate') or 0) * 100, 0)}%")
        if h.get("nifty100_reference"):
            typer.echo(f"  NIFTY 100 reference: {h['nifty100_reference']}")
        for key in ("negative_surprise_check", "opposite_side_check"):
            if h.get(key):
                a = h[key]["splits"].get("all", {})
                typer.echo(f"  {key}: n={a.get('n')} excess {f(a.get('mean_excess_pct'))}% t={f(a.get('t_stat'))}")
        q = ch["splits"].get("all", {}).get("quintile_excess_pct") or h.get("surprise_quintiles_pct")
        if q:
            typer.echo("  quintiles (all splits, excess %): " + "  ".join(f"{k} {v:+.2f}" for k, v in q.items()))


@app.command()
def portfolios(no_save: bool = False) -> None:
    """Pre-registered portfolio simulation of the supported signals (docs/hypotheses.md, iteration 6)."""
    from mint.backtest.portfolio_runner import run_portfolios
    run = run_portfolios(echo=typer.echo, persist=not no_save)
    typer.echo(f"\nrun {run['run_id']}  registry commit {run['registry_commit']}  costs {run['costs']}")
    for u, res in run["universes"].items():
        typer.echo(f"  {u}: decision {res['decision']}")


@app.command("pit-register")
def pit_register() -> None:
    """Register every symbol ever in the point-in-time ex-100 universe (for its filings ingest)."""
    from mint.backtest.pit_runner import register_pit_universe
    register_pit_universe(echo=typer.echo)


@app.command("pit-test")
def pit_test(no_save: bool = False) -> None:
    """Survivorship-safe re-test on a point-in-time universe (docs/hypotheses.md, iteration 7)."""
    from mint.backtest.pit_runner import run_pit
    run = run_pit(echo=typer.echo, persist=not no_save)
    typer.echo(f"\nrun {run['run_id']}  registry {run['registry_commit']}")
    typer.echo(f"verdicts: {run['verdicts']}\nshrinkage: {run['shrinkage']}\nS2/S3: {run['S2_S3_status']['status']} "
               f"({run['S2_S3_status']['with_parsed_filings']}/{run['S2_S3_status']['symbols_ever_in_PIT_ex100']} symbols with filings)")


@app.command("paper")
def paper_cmd(action: str = typer.Argument("show", help="record | show"), force: bool = False) -> None:
    """Forward paper tracking of the pre-registered portfolios (hypothetical; no orders)."""
    from mint.pipeline import paper
    if action == "record":
        typer.echo(paper.record(force=force))
        return
    res = paper.nav()
    if not res.get("started"):
        typer.echo("no paper decisions yet: `mint paper record`")
        return
    typer.echo(f"started {res['start']}; decisions {res['decisions']}; prices to {res['last_price_date']}")
    for p, v in res["portfolios"].items():
        typer.echo(f"  {p:<11} return {v['return_pct']:+.2f}%  holdings {v['holdings']}" if v["return_pct"] is not None
                   else f"  {p:<11} not yet traded")


@app.command("hypotheses-show")
def hypotheses_show(registry: str = "iteration5") -> None:
    """Print the latest stored run of a registry."""
    from mint.backtest.hypothesis_runner import latest_runs
    from mint.storage.db import connect
    with connect(read_only=True) as con:
        run = next((r for r in latest_runs(con) if r.get("registry", "iteration3") == registry), None)
    if run is None:
        raise typer.BadParameter(f"no run for {registry}")
    _print_run(run)


@app.command("graph-build")
def graph_build(symbols: Optional[str] = typer.Option(None, help="Comma-separated NSE symbols"),
                index: Optional[str] = typer.Option(None, help="Only members of this index, e.g. 'NIFTY 100'"),
                limit: Optional[int] = typer.Option(None, help="First N by market cap"),
                workers: int = typer.Option(3, help="Parallel AI calls (writes stay serial)"),
                force: bool = typer.Option(False, help="Rebuild companies already built with this task version"),
                dry_run: bool = typer.Option(False, help="Show what would be built; no AI calls"),
                all_: bool = typer.Option(False, "--all", help="Allow a run over the whole universe")) -> None:
    """Company ecosystem graph: AI-proposed suppliers/customers/competitors as hypothesis edges (~$0.05/company)."""
    if not (symbols or index or limit or all_):
        raise typer.BadParameter("pass --symbols, --index, --limit N or --all (each company is one AI call)")
    from mint.pipeline.company_graph import build_batch
    build_batch(symbols.split(",") if symbols else None, index, limit, workers, force, dry_run, echo=typer.echo)


@app.command()
def health() -> None:
    """Data freshness, last runs, and open data-quality issues."""
    from mint.web.queries import health_summary
    h = health_summary()
    typer.echo(json.dumps(h, indent=2, default=str))


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    """Run the local web terminal."""
    import uvicorn
    uvicorn.run("mint.web.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
