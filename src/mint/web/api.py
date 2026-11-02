"""JSON API behind the terminal UI. Read-only over the databases, except the explicit AI research action.

Live data (streaming news, intraday quotes, index levels) comes from the in-process LiveHub when the server runs
one (`request.app.state.hub`); every endpoint degrades to stored data when it does not.
"""

from __future__ import annotations

import asyncio
import json
import queue
from datetime import datetime, timezone

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from mint.analytics.technicals import compute_indicators
from mint.pipeline.ingest import BENCHMARK_ID
from mint.storage import repo
from mint.storage.db import connect
from mint.web.universe import _table_exists, json_safe, universe

router = APIRouter(prefix="/api")


def _hub(request: Request):
    return getattr(request.app.state, "hub", None)


def _csv(v: str | None) -> list[str] | None:
    return [x for x in (v or "").split(",") if x] or None


def _quotes(request: Request) -> tuple[dict, str | None]:
    hub = _hub(request)
    if hub is None:
        return {}, None
    try:
        q = hub.quotes()
    except Exception:  # live layer problems must not take pages down
        return {}, None
    as_of = max((str(v.get("as_of")) for v in q.values() if v.get("as_of")), default=None)
    return q, as_of


def _overlay(rows: list[dict], quotes: dict) -> list[dict]:
    """Live last price and change over stored rows (same symbols; values only where the quote has them)."""
    if not quotes:
        return rows
    out = []
    for r in rows:
        q = quotes.get(r["symbol"])
        if q and q.get("ltp") is not None:
            r = {**r, "ltp": q["ltp"], "chg": q.get("pct_change", r["chg"])}
        out.append(r)
    return out


# ---------------------------------------------------------------- universe / market
@router.get("/universe")
def api_universe(request: Request):
    u = universe()
    quotes, q_at = _quotes(request)
    return JSONResponse(json_safe({"rows": _overlay(u["rows"], quotes), "as_of": u["as_of"], "quotes_as_of": q_at}))


@router.get("/quotes")
def api_quotes(request: Request):
    quotes, q_at = _quotes(request)
    slim = {s: {"symbol": s, "ltp": q.get("ltp"), "pct_change": q.get("pct_change"), "change": q.get("change")} for s, q in quotes.items()}
    return JSONResponse(json_safe({"as_of": q_at, "quotes": slim}))


@router.get("/market")
def api_market(request: Request):
    hub = _hub(request)
    indices = []
    if hub is not None:
        try:
            indices = hub.indices()
        except Exception:
            indices = []
    spark = None
    with connect(read_only=True) as con:
        b = repo.bars(con, BENCHMARK_ID)
    if len(b) > 1:
        spark = [round(float(x), 2) for x in b["close"].tail(60)]
        if not indices:  # stored benchmark when no live index feed
            c, p = float(b["close"].iloc[-1]), float(b["close"].iloc[-2])
            indices = [{"name": "NIFTY 50", "last": c, "change": c - p, "pct_change": (c / p - 1) * 100, "as_of": str(b["date"].iloc[-1])}]
    order = ["NIFTY 50", "NIFTY BANK", "NIFTY NEXT 50", "NIFTY MIDCAP 100", "NIFTY SMALLCAP 100", "INDIA VIX", "NIFTY 500", "NIFTY IT",
             "NIFTY FIN SERVICE", "NIFTY AUTO", "NIFTY PHARMA", "NIFTY FMCG", "NIFTY METAL", "NIFTY REALTY", "NIFTY ENERGY", "NIFTY PSU BANK"]
    rank = {n: i for i, n in enumerate(order)}
    indices = sorted(indices, key=lambda i: rank.get(i.get("name"), 999))
    for i in indices:
        if i.get("name") == "NIFTY 50" and spark:
            i["spark"] = spark
    u = universe()
    return JSONResponse(json_safe({"as_of": u["as_of"], "indices": indices, "live": hub is not None}))


# ---------------------------------------------------------------- ideas
_ideas_cache: dict = {}


@router.get("/ideas")
def api_ideas(request: Request):
    """Actionable ideas right now (setups with plans, setting-up watches, catalysts, live triggers, tested screens)."""
    import time
    from mint.config import db_path, load_config
    from mint.pipeline import ideas
    quotes, q_at = _quotes(request)
    path = db_path()
    key = (path.stat().st_mtime if path.exists() else None, q_at)
    hit = _ideas_cache.get("value")
    if hit is not None and _ideas_cache.get("key") == key and time.monotonic() - _ideas_cache["t"] < 30:
        return JSONResponse(hit)
    hub = _hub(request)
    news = hub.news(limit=400, materiality="high") if hub is not None else _stored_news(400, None, None, None, None, "high")
    u = universe()
    with connect(read_only=True) as con:
        out = ideas.build(con, quotes, news, u["rows"], load_config(), frames_key=key[0])
    value = json_safe(out)
    _ideas_cache.update(key=key, value=value, t=time.monotonic())
    return JSONResponse(value)


# ---------------------------------------------------------------- company
@router.get("/company/{symbol}")
def api_company(symbol: str, request: Request):
    sym = symbol.upper()
    u = universe()
    row = next((r for r in u["rows"] if r["symbol"] == sym), None)
    a = u["analyses"].get(sym)
    iid = f"NSE:{sym}"
    with connect(read_only=True) as con:
        inst = con.execute("SELECT name, isin, industry FROM instruments WHERE instrument_id = ?", [iid]).fetchone()
        sec = con.execute("SELECT name, isin FROM securities WHERE symbol = ?", [sym]).fetchone() if _table_exists(con, "securities") else None
        if row is None and inst is None and sec is None:
            raise HTTPException(404, f"{sym} is not a known NSE equity")
        segments = con.execute("""
            WITH latest AS (
                SELECT filing_id FROM filed_segments WHERE instrument_id = ?
                GROUP BY filing_id, period_end, basis ORDER BY period_end DESC, (basis = 'consolidated') DESC LIMIT 1)
            SELECT segment, revenue, period_end FROM filed_segments WHERE filing_id = (SELECT filing_id FROM latest)
            ORDER BY revenue DESC NULLS LAST""", [iid]).df().to_dict("records")
        actions = con.execute("SELECT ex_date, action_type, value FROM corporate_actions WHERE instrument_id = ? ORDER BY ex_date DESC LIMIT 30",
                              [iid]).df().to_dict("records")
        ent = con.execute("SELECT attrs FROM entities WHERE entity_id = ?", [iid]).fetchone()
    tot = sum(s["revenue"] for s in segments if s["revenue"] and s["revenue"] > 0)  # one filing, one basis: shares are comparable
    for s in segments:
        s["share"] = s["revenue"] / tot * 100 if tot and s["revenue"] and s["revenue"] > 0 else None
    aliases = []
    if ent and ent[0]:
        try:
            aliases = json.loads(ent[0]).get("aliases") or []
        except (TypeError, ValueError):
            aliases = []
    peers = []
    industry = (a or {}).get("industry") or (inst[2] if inst else None)
    if industry:
        peers = sorted([r for r in u["rows"] if r["industry"] == industry], key=lambda r: -(r["mcap"] or 0))[:25]
    quotes, _ = _quotes(request)
    row = _overlay([row], quotes)[0] if row else None
    analysis = None
    if a:  # the UI does not need the score/plan inputs or raw reconciliation tables
        analysis = {k: a.get(k) for k in ("as_of", "price", "technicals", "fundamentals", "earnings", "plan", "score", "status")}
    return JSONResponse(json_safe({
        "symbol": sym, "name": (a or {}).get("name") or (inst[0] if inst else None) or (sec[0] if sec else sym),
        "industry": industry, "isin": (inst[1] if inst else None) or (sec[1] if sec else None),
        "tags": row["tags"] if row else [], "coverage": "full" if a else "price", "row": row,
        "quote": quotes.get(sym), "analysis": analysis,
        "quarters": ((a or {}).get("fundamentals") or {}).get("quarters") or [],
        "segments": segments, "peers": peers, "actions": actions, "notes": (a or {}).get("data_flags") or [],
        "graph": {"mapped": bool(row and row["links"]), "links": row["links"] if row else 0, "aliases": aliases},
    }))


@router.post("/company/{symbol}/research")
def api_research(symbol: str):
    from mint.ai.provider import AIError
    from mint.pipeline.research import thesis_review
    try:
        res = thesis_review(f"NSE:{symbol.upper()}")
    except KeyError as e:
        raise HTTPException(404, str(e))
    except AIError as e:
        raise HTTPException(502, str(e))
    return JSONResponse(json_safe({"review": res["review"], "ai_meta": res["ai_meta"]}))


@router.get("/bars/{symbol}")
def api_bars(symbol: str, request: Request):
    sym = symbol.upper()
    iid = f"NSE:{sym}"
    with connect(read_only=True) as con:
        b = repo.bars(con, iid)
        adjusted = True
        if b.empty and _table_exists(con, "market_eod"):
            b = con.execute("SELECT date, open, high, low, close, volume FROM market_eod WHERE symbol = ? ORDER BY date", [sym]).df()
            if not b.empty and _table_exists(con, "nse_corporate_actions"):
                from mint.backtest.pit_universe import adjustment_factors
                acts = con.execute("SELECT ex_date, factor FROM nse_corporate_actions WHERE symbol = ? AND factor IS NOT NULL", [sym]).df()
                f = adjustment_factors(pd.DatetimeIndex(pd.to_datetime(b["date"])), acts).to_numpy()
                for c in ("open", "high", "low", "close"):
                    b[c] = b[c] / f
                adjusted = True
            else:
                adjusted = False
    if b.empty:
        raise HTTPException(404, "no price history")
    df = b.copy()
    df.index = pd.to_datetime(df["date"])
    from mint.analytics.signals import provisional_frame
    quotes, _ = _quotes(request)
    frame, live = provisional_frame(df[["open", "high", "low", "close", "volume"]].astype(float), quotes.get(sym))
    ind = compute_indicators(frame)
    t = [d.strftime("%Y-%m-%d") for d in ind.index]

    def series(col):
        return [{"time": d, "value": round(float(v), 2)} for d, v in zip(t, ind[col]) if pd.notna(v)]
    candles = [{"time": d, "open": round(float(r.open), 2), "high": round(float(r.high), 2), "low": round(float(r.low), 2),
                "close": round(float(r.close), 2)} for d, r in zip(t, ind.itertuples()) if pd.notna(r.close)]
    volume = [{"time": d, "value": float(v)} for d, v in zip(t, ind["volume"]) if pd.notna(v)]
    return JSONResponse({"candles": candles, "volume": volume, "sma20": series("sma20"), "sma50": series("sma50"),
                         "sma200": series("sma200"), "adjusted": adjusted, "live": live})


# ---------------------------------------------------------------- graph
def _enrich(nodes: list[dict]) -> list[dict]:
    by = {r["symbol"]: r for r in universe()["rows"]}
    for n in nodes:
        r = by.get(n.get("symbol") or "")
        if r:
            n.update(ltp=r["ltp"], chg=r["chg"], mcap=r["mcap"], industry=n.get("industry") or r["industry"])
    return nodes


@router.get("/graph/{entity_id:path}/impact")
def api_impact(entity_id: str, shock: int = 1):
    from mint.graph import query as gq
    with connect(read_only=True) as con:
        rows = gq.impact(con, entity_id, shock=1 if shock >= 0 else -1)
    return JSONResponse(json_safe({"rows": rows}))


@router.get("/graph/{entity_id:path}")
def api_graph(entity_id: str, depth: int = 1, types: str | None = None, industry: bool = False, min_confidence: float = 0.0):
    from mint.graph import query as gq
    with connect(read_only=True) as con:
        exists = con.execute("SELECT 1 FROM entities WHERE entity_id = ?", [entity_id]).fetchone()
        if not exists:
            raise HTTPException(404, f"unknown entity {entity_id}")
        g = gq.neighborhood(con, entity_id, depth=max(1, min(depth, 3)), rel_types=_csv(types),
                            include_industry=industry or entity_id.startswith("industry:"), min_confidence=min_confidence)
        mapped = entity_id in gq.built(con)
        units = [n["id"] for n in g["nodes"] if n["type"] == "business_unit"]
        parents = {}
        if units:
            for uid, pid, name, etype in con.execute(
                    f"SELECT r.src_id, r.dst_id, e.name, e.entity_type FROM relationships r JOIN entities e ON e.entity_id = r.dst_id "
                    f"WHERE r.rel_type = 'subsidiary_of' AND r.src_id IN ({','.join('?' * len(units))})", units).fetchall():
                parents[uid] = {"id": pid, "label": name, "type": etype, "symbol": pid[4:] if pid.startswith("NSE:") else None,
                                "listed": pid.startswith("NSE:"), "industry": None, "depth": 1, "degree": 0}
    for n in g["nodes"]:
        if n["id"] in parents:
            n["parent"] = parents[n["id"]]
    g["nodes"] = _enrich(g["nodes"] + [])
    for n in g["nodes"]:
        if n.get("parent"):
            n["parent"] = _enrich([n["parent"]])[0]
    g["mapped"] = mapped
    return JSONResponse(json_safe(g))


# ---------------------------------------------------------------- search
@router.get("/search")
def api_search(q: str = "", limit: int = 20):
    q = q.strip()
    if len(q) < 1:
        return {"hits": []}
    ql = q.lower()
    rows = universe()["rows"]
    scored = []
    for r in rows:
        s, n = r["symbol"].lower(), r["name"].lower()
        score = 100 if s == ql else 80 if s.startswith(ql) else 60 if n.startswith(ql) else 40 if ql in n else 0
        if score:
            scored.append((score + min((r["mcap"] or 0) / 1e13, 10), r))
    scored.sort(key=lambda x: -x[0])
    hits = [{"id": f"NSE:{r['symbol']}", "label": r["name"], "type": "company", "symbol": r["symbol"], "industry": r["industry"]}
            for _, r in scored[:limit]]
    seen = {h["id"] for h in hits}
    try:
        from mint.graph import query as gq
        with connect(read_only=True) as con:
            for h in gq.search(con, q, limit=limit):
                if h["id"] not in seen:
                    hits.append(h)
                    seen.add(h["id"])
    except ImportError:
        pass
    # alias matches ("jio" -> RELIANCE) outrank weak substring matches on company names
    hits.sort(key=lambda h: 0 if (h.get("symbol") or "").lower() == ql else 1 if h.get("match") else 2)
    return JSONResponse(json_safe({"hits": hits[:limit]}))


# ---------------------------------------------------------------- news
_MAT_RANK = {"high": 3, "medium": 2, "low": 1, "routine": 0}


def _stored_news(limit: int, before: str | None, q: str | None, symbols: list[str] | None, categories: list[str] | None,
                 materiality: str | None) -> list[dict]:
    """Exchange announcements from the main database, in the live feed's item shape."""
    sql, params = "SELECT * FROM announcements WHERE 1=1", []
    if before:
        sql += " AND disseminated_at < ?"
        params.append(before)
    if symbols:
        sql += f" AND symbol IN ({','.join('?' * len(symbols))})"
        params += symbols
    if categories:
        sql += f" AND category IN ({','.join('?' * len(categories))})"
        params += categories
    if materiality in ("high", "medium"):
        sql += " AND materiality IN ('high', 'medium')" if materiality == "medium" else " AND materiality = 'high'"
    if q:
        sql += " AND (subject ILIKE ? OR body ILIKE ? OR company ILIKE ? OR symbol ILIKE ?)"
        params += [f"%{q}%"] * 4
    sql += " ORDER BY disseminated_at DESC NULLS LAST LIMIT ?"
    params.append(limit)
    with connect(read_only=True) as con:
        df = con.execute(sql, params).df()
    return [{"news_id": r["ann_id"], "kind": "filing", "source": "nse_announcements", "source_label": "NSE",
             "title": f"{r['company'] or r['symbol']}: {r['subject']}", "summary": r["body"], "url": r["attachment_url"],
             "published_at": r["disseminated_at"].isoformat() if pd.notna(r["disseminated_at"]) else None,
             "category": r["category"], "materiality": r["materiality"], "symbols": [r["symbol"]] if r["symbol"] else [],
             "industry": r["industry"]} for r in df.to_dict("records")]


@router.get("/news")
def api_news(request: Request, limit: int = 150, before: str | None = None, q: str | None = None, sources: str | None = None,
             kinds: str | None = None, symbols: str | None = None, categories: str | None = None, materiality: str | None = None):
    limit = max(1, min(limit, 500))
    hub = _hub(request)
    syms = [s.upper() for s in _csv(symbols) or []] or None
    if hub is not None:
        items = hub.news(limit=limit, before=before, q=q, sources=_csv(sources), kinds=_csv(kinds), symbols=syms,
                         categories=_csv(categories), materiality=materiality)
        try:
            counts = hub.source_counts()
        except AttributeError:
            counts = None
        filings_wanted = not (_csv(kinds) and "filing" not in _csv(kinds)) and not (_csv(sources) and not {"nse", "nse_announcements"} & set(_csv(sources)))
        if syms and filings_wanted and len(items) < limit:
            # the live store only seeds recent filings; company views also want the stored history
            seen = {n["news_id"] for n in items}
            older = [n for n in _stored_news(limit, before, q, syms, _csv(categories), materiality) if n["news_id"] not in seen]
            items = sorted(items + older, key=lambda n: n.get("published_at") or "", reverse=True)[:limit]
    else:
        items = [] if (_csv(kinds) and "filing" not in _csv(kinds)) or (_csv(sources) and "nse_announcements" not in _csv(sources)) \
            else _stored_news(limit, before, q, syms, _csv(categories), materiality)
        counts = None
    if counts is None:
        agg: dict[tuple, int] = {}
        for n in items:
            agg[(n["source"], n.get("source_label") or n["source"])] = agg.get((n["source"], n.get("source_label") or n["source"]), 0) + 1
        counts = [{"source": s, "label": lbl, "n": c} for (s, lbl), c in sorted(agg.items(), key=lambda x: -x[1])]
    return JSONResponse(json_safe({"items": items, "sources": counts, "live": hub is not None}))


@router.get("/stream")
async def api_stream(request: Request):
    """Server-sent events: new news items, quote/index refreshes and poller status, plus a heartbeat."""
    hub = _hub(request)
    q = hub.subscribe() if hub is not None else None

    async def gen():
        try:
            yield f"data: {json.dumps({'type': 'hello', 'live': hub is not None, 'at': datetime.now(timezone.utc).isoformat()})}\n\n"
            if hub is not None:
                try:
                    yield f"data: {json.dumps(json_safe({'type': 'status', **_status(hub)}))}\n\n"
                except Exception:
                    pass
            idle = 0.0
            while not await request.is_disconnected():
                ev = None
                if q is not None:
                    try:
                        ev = q.get_nowait()
                    except queue.Empty:
                        ev = None
                if ev is not None:
                    idle = 0.0
                    yield f"data: {json.dumps(json_safe(ev))}\n\n"
                    continue
                await asyncio.sleep(0.5)
                idle += 0.5
                if idle >= 15:
                    idle = 0.0
                    yield ": keep-alive\n\n"
        finally:
            if q is not None:
                hub.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _status(hub) -> dict:
    st = hub.status()
    return {"pollers": st.get("pollers", st), "market_open": st.get("market_open")}


@router.get("/status")
def api_status(request: Request):
    hub = _hub(request)
    u = universe()
    with connect(read_only=True) as con:
        rels = con.execute("SELECT count(*) FROM relationships WHERE rel_type <> 'industry_member'").fetchone()[0]
    return JSONResponse(json_safe({"as_of": u["as_of"], "rows": len(u["rows"]), "ecosystem_edges": rels,
                                   "live": _status(hub) if hub is not None else None}))
