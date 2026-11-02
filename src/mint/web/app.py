"""Local web terminal: FastAPI serving the React terminal (web-ui/ built into web/dist), its JSON API (web/api.py),
the live data hub, and the server-rendered research pages under /lab.

Bind to 127.0.0.1 only: this is a personal tool, and exchange data must not be redistributed.
"""

from __future__ import annotations

import logging
import math
import os
from contextlib import asynccontextmanager
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from mint.storage.db import connect
from mint.web.api import router as api_router
from mint.web.queries import health_summary

HERE = Path(__file__).parent
DIST = HERE / "dist"
log = logging.getLogger("mint.web")


def _live_enabled() -> bool:
    if os.environ.get("MINT_LIVE", "1").lower() in ("0", "false", "no"):
        return False
    from mint.config import load_config
    return bool(load_config().get("live", {}).get("enabled", True))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.hub = None
    if _live_enabled():
        try:
            from mint.live.hub import LiveHub
            hub = LiveHub()
            hub.start()
            app.state.hub = hub
        except Exception as e:  # the terminal still works on stored data
            log.warning("live hub not started: %s", e)
    try:
        yield
    finally:
        if app.state.hub is not None:
            app.state.hub.stop()


app = FastAPI(title="MINT", docs_url="/api/docs", lifespan=lifespan)
app.state.hub = None
app.add_middleware(GZipMiddleware, minimum_size=2048)
app.include_router(api_router)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")
    app.mount("/fonts", StaticFiles(directory=DIST / "fonts"), name="fonts")
templates = Jinja2Templates(directory=HERE / "templates")


# ---------------------------------------------------------------- terminal (single-page app)
def _spa() -> FileResponse | HTMLResponse:
    index = DIST / "index.html"
    if not index.exists():
        return HTMLResponse("<h1>Terminal not built</h1><p>Run <code>cd web-ui && npm install && npm run build</code>.</p>", 503)
    return FileResponse(index, headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
@app.get("/screener", include_in_schema=False)
@app.get("/news", include_in_schema=False)
@app.get("/watchlist", include_in_schema=False)
@app.get("/ideas", include_in_schema=False)
@app.get("/graph", include_in_schema=False)
def spa_root():
    return _spa()


@app.get("/c/{symbol}", include_in_schema=False)
@app.get("/graph/{entity_id:path}", include_in_schema=False)
def spa_deep(symbol: str | None = None, entity_id: str | None = None):
    return _spa()


# ---------------------------------------------------------------- lab: server-rendered research pages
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


def _page(request: Request, name: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, ctx)


@app.get("/lab", include_in_schema=False)
def lab_index():
    return RedirectResponse("/lab/screen", status_code=303)


@app.get("/lab/health", response_class=HTMLResponse)
def health(request: Request):
    try:
        h = health_summary()
    except FileNotFoundError as e:
        h = {"runs": [], "sources": [], "issues": [], "ai_calls": [], "graph": [], "error": str(e)}
    return _page(request, "health.html", h=h)


@app.get("/lab/backtests", response_class=HTMLResponse)
def backtests(request: Request):
    from mint.backtest.runner import list_runs
    with connect(read_only=True) as con:
        runs = list_runs(con)
    return _page(request, "backtests.html", runs=runs)


@app.get("/lab/backtests/{run_id}", response_class=HTMLResponse)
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


@app.get("/lab/hypotheses", response_class=HTMLResponse)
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


@app.get("/lab/screen", response_class=HTMLResponse)
def screen_page(request: Request):
    """Momentum + revenue-growth screen: today's members of the pre-registered portfolios, with evidence."""
    from mint.backtest.portfolio_runner import latest_run
    from mint.storage import repo
    with connect(read_only=True) as con:
        analyses = [a["payload"] | {"_computed_at": a["computed_at"]} for a in repo.latest_analyses(con)]
        n100 = {i.instrument_id for i in repo.instruments(con, "NIFTY 100")}
        run = latest_run(con)
    rows = [r for r in analyses if r.get("screen")]
    for r in rows:
        r["_price_flags"] = [f for f in (r.get("data_flags") or []) if "discontinuity" in f]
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


@app.get("/lab/paper", response_class=HTMLResponse)
def paper_page(request: Request):
    from mint.pipeline import paper
    try:
        res = paper.nav()
    except Exception as e:  # pricing gaps should not take the page down
        res = {"started": False, "error": f"{type(e).__name__}: {e}"}
    with connect(read_only=True) as con:
        log_ = con.execute("""SELECT decision_date, portfolio, count(*) n FROM paper_decisions GROUP BY 1, 2
                              ORDER BY 1 DESC, 2""").df().to_dict("records")
    return _page(request, "paper.html", res=res, log=log_)


@app.get("/lab/portfolio", response_class=HTMLResponse)
def portfolio_page(request: Request):
    from mint.backtest.portfolio_runner import latest_run
    with connect(read_only=True) as con:
        run = latest_run(con)
    return _page(request, "portfolio.html", run=run)


@app.get("/lab/api/backtests/{run_id}/equity")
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


# Old bookmarks keep working.
_MOVED = {"/screen": "/lab/screen", "/backtests": "/lab/backtests", "/hypotheses": "/lab/hypotheses", "/portfolio": "/lab/portfolio",
          "/paper": "/lab/paper", "/health": "/lab/health", "/opportunities": "/screener?q=setup%20%3D%20qualifying", "/discover": "/graph"}
for _old, _new in _MOVED.items():
    app.add_api_route(_old, (lambda to: (lambda: RedirectResponse(to, status_code=308)))(_new), include_in_schema=False)
