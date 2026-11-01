"""Local web terminal (FastAPI + server-rendered Jinja templates + vendored lightweight-charts).

Read-only over the database except the explicit AI actions (discover, research), which run synchronously.
Bind to 127.0.0.1 only: this is a personal tool, and exchange data must not be redistributed.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from mint.ai.provider import AIError
from mint.analytics.technicals import compute_indicators
from mint.graph import store as graph
from mint.pipeline.ingest import BENCHMARK_ID
from mint.storage import repo
from mint.storage.db import connect
from mint.web.queries import health_summary

HERE = Path(__file__).parent
app = FastAPI(title="MINT", docs_url="/api/docs")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


# ---------------------------------------------------------------- formatting filters
def _bad(v) -> bool:
    from jinja2 import Undefined
    return v is None or isinstance(v, Undefined) or (isinstance(v, float) and math.isnan(v))


def f_num(v, d: int = 2) -> str:
    return "–" if _bad(v) else f"{v:,.{d}f}"


def f_pct(v, d: int = 1, sign: bool = True) -> str:
    return "–" if _bad(v) else (f"{v:+.{d}f}%" if sign else f"{v:.{d}f}%")


def f_cr(v) -> str:
    """INR -> crore (1 crore = 10 million)."""
    return "–" if _bad(v) else f"₹{v / 1e7:,.0f} cr"


def f_cls(v) -> str:
    return "" if _bad(v) else ("up" if v > 0 else "dn" if v < 0 else "")


templates.env.filters.update(num=f_num, pct=f_pct, cr=f_cr, cls=f_cls)


def score_status() -> dict:
    """Pre-declared UI rule (docs/hypotheses.md, iteration 4): when no component keeps a weight >= 1.0 after the
    evidence-driven re-weighting, the composite is an unvalidated ranking and must be labelled as such."""
    from mint.config import load_config
    w = load_config()["scoring"]["weights"]
    strong = sorted(k for k, v in w.items() if v >= 1.0)
    return {"validated_weighting": bool(strong), "strong_components": strong}


templates.env.globals["score_status"] = score_status


def _analyses() -> list[dict]:
    try:
        with connect(read_only=True) as con:
            return [a["payload"] | {"_computed_at": a["computed_at"]} for a in repo.latest_analyses(con)]
    except FileNotFoundError:
        return []


def _page(request: Request, name: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, ctx)


STATUS_ORDER = {"qualifying": 0, "below_threshold": 1, "no_setup": 2, "incomplete": 3}


# ---------------------------------------------------------------- pages
@app.get("/", response_class=HTMLResponse)
def overview(request: Request):
    rows = _analyses()
    rows.sort(key=lambda r: -((r.get("score") or {}).get("total") or 0))
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.get("status")] = counts.get(r.get("status"), 0) + 1
    bench, news, industries = None, [], []
    try:
        with connect(read_only=True) as con:
            b = repo.bars(con, BENCHMARK_ID)
            if len(b) > 1:
                bench = {"close": b["close"].iloc[-1], "chg": (b["close"].iloc[-1] / b["close"].iloc[-2] - 1) * 100,
                         "date": b["date"].iloc[-1], "ret_1m": (b["close"].iloc[-1] / b["close"].iloc[-22] - 1) * 100}
            news = repo.announcements(con, limit=40, min_materiality="medium").to_dict("records")
    except FileNotFoundError:
        pass
    agg: dict[str, list] = {}
    for r in rows:
        agg.setdefault(r.get("industry") or "?", []).append(r)
    for ind, rs in agg.items():
        r1m = [x["price"]["ret_1m_pct"] for x in rs if (x.get("price") or {}).get("ret_1m_pct") is not None]
        r3m = [x["price"]["ret_3m_pct"] for x in rs if (x.get("price") or {}).get("ret_3m_pct") is not None]
        up = sum(1 for x in rs if (x.get("technicals") or {}).get("trend") == "uptrend")
        industries.append({"industry": ind, "eid": graph.industry_entity_id(ind), "n": len(rs), "ret_1m": sum(r1m) / len(r1m) if r1m else None,
                           "ret_3m": sum(r3m) / len(r3m) if r3m else None, "uptrend": up})
    industries.sort(key=lambda x: -(x["ret_3m"] if x["ret_3m"] is not None else -999))
    return _page(request, "overview.html", rows=rows, counts=counts, bench=bench, news=news, industries=industries)


@app.get("/opportunities", response_class=HTMLResponse)
def opportunities(request: Request):
    rows = _analyses()
    rows.sort(key=lambda r: (STATUS_ORDER.get(r.get("status"), 9), -((r.get("score") or {}).get("total") or 0)))
    groups = {k: [r for r in rows if r.get("status") == k] for k in STATUS_ORDER}
    from mint.backtest.runner import latest_evidence
    try:
        with connect(read_only=True) as con:
            evidence = {s: latest_evidence(con, s) for s in ("breakout", "pullback")}
    except FileNotFoundError:
        evidence = {}
    return _page(request, "opportunities.html", groups=groups, evidence=evidence)


@app.get("/c/{symbol}", response_class=HTMLResponse)
def company(request: Request, symbol: str):
    symbol = symbol.upper()
    a = next((r for r in _analyses() if r["symbol"] == symbol), None)
    if a is None:
        raise HTTPException(404, f"{symbol} is not in the analysed universe")
    if not a.get("price"):
        return _page(request, "nodata.html", a=a)
    iid = a["instrument_id"]
    with connect(read_only=True) as con:
        news = repo.announcements(con, iid, limit=60).to_dict("records")
        hist = repo.analysis_history(con, iid).to_dict("records")
        issues = con.execute("SELECT severity, check_name, detail, detected_at FROM data_issues WHERE instrument_id = ? "
                             "ORDER BY detected_at DESC LIMIT 20", [iid]).df().to_dict("records")
        rels = graph.edges(con, iid).to_dict("records")
        ents = graph.entities(con).set_index("entity_id")["name"].to_dict()
        actions = con.execute("SELECT ex_date, action_type, value, source FROM corporate_actions WHERE instrument_id = ? "
                              "ORDER BY ex_date DESC", [iid]).df().to_dict("records")
        fin_src = con.execute("SELECT source, basis, max(retrieved_at) AS retrieved FROM financials WHERE instrument_id = ? "
                              "GROUP BY source, basis", [iid]).df().to_dict("records")
        # one filing only: latest quarter with segments, consolidated basis when filed (never mix bases)
        segments = con.execute("""
            WITH latest AS (
                SELECT filing_id FROM filed_segments WHERE instrument_id = ?
                GROUP BY filing_id, period_end, basis
                ORDER BY period_end DESC, (basis = 'consolidated') DESC LIMIT 1)
            SELECT s.period_end, s.basis, s.segment, s.revenue, s.disseminated_at FROM filed_segments s
            WHERE s.filing_id = (SELECT filing_id FROM latest)
            ORDER BY s.revenue DESC NULLS LAST""", [iid]).df().to_dict("records")
        tot = sum(x["revenue"] for x in segments if x["revenue"] and x["revenue"] > 0)
        for x in segments:
            x["share"] = x["revenue"] / tot * 100 if tot and x["revenue"] and x["revenue"] > 0 else None
        from mint.backtest.runner import latest_evidence
        evidence = latest_evidence(con, a["plan"]["setup"]) if a["plan"]["setup"] in ("breakout", "pullback") else None
    peers = [r for r in _analyses() if r.get("industry") == a.get("industry") and r.get("fundamentals") and r.get("price")]
    peers.sort(key=lambda r: -((r.get("fundamentals") or {}).get("market_cap") or 0))
    return _page(request, "company.html", a=a, news=news, hist=hist, issues=issues, rels=rels, ents=ents,
                 actions=actions, peers=peers, fin_src=fin_src, evidence=evidence, segments=segments)


@app.post("/c/{symbol}/research", response_class=HTMLResponse)
def company_research(request: Request, symbol: str):
    from mint.pipeline.research import thesis_review
    try:
        res = thesis_review(f"NSE:{symbol.upper()}")
        err = None
    except (AIError, KeyError) as e:
        res, err = None, str(e)
    return _page(request, "research.html", symbol=symbol.upper(), res=res, err=err)


@app.get("/news", response_class=HTMLResponse)
def news(request: Request, materiality: str = "medium", category: str | None = None):
    with connect(read_only=True) as con:
        df = repo.announcements(con, limit=400, min_materiality=None if materiality == "all" else materiality)
        cats = con.execute("SELECT category, count(*) n FROM announcements GROUP BY 1 ORDER BY 2 DESC").df().to_dict("records")
    if category:
        df = df[df["category"] == category]
    return _page(request, "news.html", items=df.to_dict("records"), cats=cats, materiality=materiality, category=category)


@app.get("/graph", response_class=HTMLResponse)
def graph_page(request: Request, entity: str | None = None):
    with connect(read_only=True) as con:
        ents = graph.entities(con)
        rels = graph.edges(con, entity) if entity else graph.edges(con)
        exposed = graph.exposed_companies(con, [entity]) if entity else []
    names = ents.set_index("entity_id")["name"].to_dict()
    types = ents.set_index("entity_id")["entity_type"].to_dict()
    rel_rows = rels.to_dict("records")
    for r in rel_rows:
        r["evidence"] = json.loads(r["evidence"]) if r.get("evidence") else []
    non_company = ents[ents["entity_type"] != "company"].to_dict("records")
    return _page(request, "graph.html", entity=entity, names=names, types=types, rels=rel_rows,
                 nodes=non_company, exposed=exposed[:60])


@app.get("/discover", response_class=HTMLResponse)
def discover_form(request: Request):
    with connect(read_only=True) as con:
        past = graph.entities(con, "event").sort_values("created_at", ascending=False).head(20).to_dict("records")
    return _page(request, "discover.html", res=None, err=None, text="", past=past)


@app.post("/discover", response_class=HTMLResponse)
def discover_run(request: Request, text: str = Form(...), source: str = Form("user")):
    from mint.pipeline.discover import discover
    res, err = None, None
    try:
        res = discover(text, source=source or "user")
    except (AIError, ValueError) as e:
        err = str(e)
    with connect(read_only=True) as con:
        past = graph.entities(con, "event").sort_values("created_at", ascending=False).head(20).to_dict("records")
    return _page(request, "discover.html", res=res, err=err, text=text, past=past)


@app.get("/health", response_class=HTMLResponse)
def health(request: Request):
    try:
        h = health_summary()
    except FileNotFoundError as e:
        h = {"runs": [], "sources": [], "issues": [], "ai_calls": [], "graph": [], "error": str(e)}
    return _page(request, "health.html", h=h)


@app.get("/backtests", response_class=HTMLResponse)
def backtests(request: Request):
    from mint.backtest.runner import list_runs
    with connect(read_only=True) as con:
        runs = list_runs(con)
    return _page(request, "backtests.html", runs=runs)


@app.get("/backtests/{run_id}", response_class=HTMLResponse)
def backtest_detail(request: Request, run_id: str, setup: str = "breakout", stream: str = "qualifying"):
    from mint.backtest.runner import load_run, load_trades
    with connect(read_only=True) as con:
        run = load_run(con, run_id)
        if run is None:
            raise HTTPException(404, "unknown run")
        tr = load_trades(con, run_id)
    sig = tr[(tr["variant"] == "signal") & (tr["setup"] == setup) & (tr["stream"] == stream)]
    recent = sig.sort_values("signal_date", ascending=False).head(150).to_dict("records")
    setups_ = sorted(tr["setup"].unique()) if not tr.empty else []
    return _page(request, "backtest_detail.html", run=run, recent=recent, setup=setup, stream=stream, setups=setups_)


@app.get("/hypotheses", response_class=HTMLResponse)
def hypotheses_page(request: Request):
    from mint.backtest.hypothesis_runner import latest_runs
    with connect(read_only=True) as con:
        runs = latest_runs(con)
    curves = {}
    for run in runs:
        for name, h in run["results"].items():
            ch = next((c for c in h["configs"] if c["config"] == h["chosen"]), None)
            if ch is None:
                continue
            per = pd.DataFrame(ch.get("periods") or [])
            if not per.empty:
                # event studies have many observations per date: average per date, then cumulate
                s = per.groupby("date")["excess"].mean().sort_index().cumsum() * 100
                curves[name] = [{"time": d, "value": round(float(v), 3)} for d, v in s.items()]
    return _page(request, "hypotheses.html", runs=runs, curves=curves)


@app.get("/screen", response_class=HTMLResponse)
def screen_page(request: Request):
    """Momentum + revenue-growth screen: today's members of the pre-registered portfolios, with evidence."""
    from mint.backtest.portfolio_runner import latest_run
    rows = [r for r in _analyses() if r.get("screen")]
    for r in rows:
        r["_price_flags"] = [f for f in (r.get("data_flags") or []) if "discontinuity" in f]
    with connect(read_only=True) as con:
        n100 = {i.instrument_id for i in repo.instruments(con, "NIFTY 100")}
        run = latest_run(con)
    ex = (run or {}).get("universes", {}).get("ex100", {})
    show_combo = (ex.get("decision") or {}).get("combo") == "show"
    lists = {}
    for key, sort in (("P1_MOM10", lambda r: r["screen"]["mom_rank"] or 1e9),
                      ("P2_GROW20", lambda r: r["screen"]["rev_rank"] or 1e9),
                      ("P3_COMBO10", lambda r: -(r["screen"]["combo_pct"] or 0))):
        lists[key] = sorted([r for r in rows if r["screen"][key]], key=sort)
    as_of = max((r.get("as_of") or "" for r in rows), default=None)
    review = (pd.Timestamp(as_of) + pd.offsets.BDay(21)).date().isoformat() if as_of else None
    eligible = sum(1 for r in rows if r["screen"]["eligible"])
    return _page(request, "screen.html", lists=lists, n100=n100, run=run, ex=ex, show_combo=show_combo,
                 as_of=as_of, review=review, eligible=eligible, universe=len(rows))


@app.get("/paper", response_class=HTMLResponse)
def paper_page(request: Request):
    from mint.pipeline import paper
    try:
        res = paper.nav()
    except Exception as e:  # pricing gaps should not take the page down
        res = {"started": False, "error": f"{type(e).__name__}: {e}"}
    with connect(read_only=True) as con:
        log = con.execute("""SELECT decision_date, portfolio, count(*) n FROM paper_decisions GROUP BY 1, 2
                             ORDER BY 1 DESC, 2""").df().to_dict("records")
    return _page(request, "paper.html", res=res, log=log)


@app.get("/portfolio", response_class=HTMLResponse)
def portfolio_page(request: Request):
    from mint.backtest.portfolio_runner import latest_run
    with connect(read_only=True) as con:
        run = latest_run(con)
    return _page(request, "portfolio.html", run=run)


@app.get("/api/backtests/{run_id}/equity")
def api_backtest_equity(run_id: str, setup: str, stream: str = "qualifying"):
    """Cumulative R by exit date: signal trades, and each baseline scaled by 1/samples so curves are comparable."""
    from mint.backtest.engine import CLOSED
    from mint.backtest.runner import load_run, load_trades
    with connect(read_only=True) as con:
        run = load_run(con, run_id)
        tr = load_trades(con, run_id)
    if run is None:
        raise HTTPException(404)
    k = run["params"].get("baseline_samples", 1) or 1
    tr = tr[(tr["setup"] == setup) & (tr["stream"] == stream) & tr["exit_reason"].isin(CLOSED)]
    out = {}
    for variant, g in tr.groupby("variant"):
        w = 1.0 if variant == "signal" else 1.0 / k
        s = (g.assign(rw=g["r_net"] * w).groupby("exit_date")["rw"].sum().sort_index().cumsum())
        out[variant] = [{"time": pd.Timestamp(d).strftime("%Y-%m-%d"), "value": round(float(v), 3)} for d, v in s.items()]
    return JSONResponse(out)


@app.get("/go")
def go(q: str = ""):
    """Command bar: '<SYMBOL>' opens a company; mnemonics open pages."""
    q = q.strip().upper()
    routes = {"OPP": "/opportunities", "NEWS": "/news", "N": "/news", "GRAPH": "/graph", "G": "/graph",
              "BT": "/backtests", "BACKTEST": "/backtests", "HY": "/hypotheses", "HYP": "/hypotheses", "PF": "/portfolio", "PORT": "/portfolio", "SCR": "/screen", "SCREEN": "/screen", "PAPER": "/paper",
              "DISC": "/discover", "HEALTH": "/health", "H": "/health", "": "/", "HOME": "/"}
    if q in routes:
        return RedirectResponse(routes[q], status_code=303)
    return RedirectResponse(f"/c/{q.split()[0]}", status_code=303)


# ---------------------------------------------------------------- JSON API
@app.get("/api/bars/{symbol}")
def api_bars(symbol: str):
    iid = f"NSE:{symbol.upper()}"
    with connect(read_only=True) as con:
        b = repo.bars(con, iid)
    if b.empty:
        raise HTTPException(404, "no bars")
    df = b.copy()
    df.index = pd.to_datetime(df["date"])
    ind = compute_indicators(df[["open", "high", "low", "close", "volume"]].astype(float))
    def series(col):
        return [{"time": d.strftime("%Y-%m-%d"), "value": round(float(v), 2)} for d, v in ind[col].items() if pd.notna(v)]
    return JSONResponse({
        "candles": [{"time": d.strftime("%Y-%m-%d"), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
                    for d, r in ind.iterrows()],
        "volume": [{"time": d.strftime("%Y-%m-%d"), "value": float(r.volume)} for d, r in ind.iterrows()],
        "sma20": series("sma20"), "sma50": series("sma50"), "sma200": series("sma200"),
        "source": "yahoo (split-adjusted)",
    })


@app.get("/api/analysis/{symbol}")
def api_analysis(symbol: str):
    a = next((r for r in _analyses() if r["symbol"] == symbol.upper()), None)
    if a is None:
        raise HTTPException(404)
    return JSONResponse(json.loads(json.dumps(a, default=str)))


@app.get("/api/opportunities")
def api_opportunities():
    rows = _analyses()
    return JSONResponse(json.loads(json.dumps([{k: r.get(k) for k in ("symbol", "status", "plan", "score", "as_of")}
                                               for r in rows], default=str)))
