"""Read models for the terminal UI: one flat row per NSE equity, assembled from stored facts.

Rows combine (a) the latest deterministic analysis for the NIFTY 500 research universe and (b) the full-market NSE
bhavcopy (`market_eod`, every traded EQ symbol) for price statistics, so the screener covers the whole market.
Bhavcopy prices are unadjusted; returns and 52-week ranges here divide by the split/bonus factors parsed from NSE
corporate actions (`pit_universe.adjustment_factors` convention: adjusted = raw / F_t). Nothing is estimated: a
value that cannot be computed is None.

The result is cached per database file modification time, so a page load costs one DuckDB read after an ingest.
"""

from __future__ import annotations


import math
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from mint.backtest.pit_universe import BREAK_HIGH, BREAK_LOW
from mint.config import db_path
from mint.storage import repo
from mint.storage.db import connect

LOOKBACK = {"r1w": 5, "r1m": 21, "r3m": 63, "r6m": 126, "r1y": 252}
_cache: dict = {}
_lock = threading.Lock()


def _f(v):
    """JSON-safe float: NaN/inf -> None."""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _mv(m) -> float | None:
    """Value of a Metric dict, only when its status is ok (UNDEFINED/missing never become numbers)."""
    return _f(m.get("value")) if isinstance(m, dict) and m.get("status") == "ok" else None


def _table_exists(con, name: str) -> bool:
    return bool(con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [name]).fetchone()[0])


def market_stats(con, sessions: int = 260, before=None) -> tuple[pd.DataFrame, str | None]:
    """Per-symbol price statistics from the last `sessions` bhavcopy sessions (only sessions before `before` when
    given, so a live session can be compared with prior ones), split/bonus adjusted."""
    if not _table_exists(con, "market_eod"):
        return pd.DataFrame(), None
    cond, params = ("WHERE date < ?", [before]) if before is not None else ("", [])
    days = [r[0] for r in con.execute(f"SELECT DISTINCT date FROM market_eod {cond} ORDER BY date DESC LIMIT ?",
                                      [*params, sessions]).fetchall()]
    if not days:
        return pd.DataFrame(), None
    start, last = min(days), max(days)
    eod = con.execute("SELECT symbol, date, close, high, low, volume, traded_value FROM market_eod WHERE date >= ? "
                      "AND date <= ? ORDER BY symbol, date", [start, last]).df()
    if _table_exists(con, "nse_corporate_actions"):
        acts = con.execute("SELECT symbol, ex_date, factor FROM nse_corporate_actions WHERE factor IS NOT NULL AND factor > 0 "
                           "AND factor <> 1 AND ex_date > ? AND ex_date <= ?", [start, last]).df()
    else:
        acts = pd.DataFrame(columns=["symbol", "ex_date", "factor"])
    eod["date"] = pd.to_datetime(eod["date"])
    factor = np.ones(len(eod))
    if len(acts):
        sym = eod["symbol"].to_numpy()
        dt = eod["date"].to_numpy()
        for a in acts.itertuples():
            factor[(sym == a.symbol) & (dt < np.datetime64(pd.Timestamp(a.ex_date)))] *= float(a.factor)
    for c in ("close", "high", "low"):
        eod[c] = eod[c] / factor
    last_ts = pd.Timestamp(last)
    out = []
    for s, g in eod.groupby("symbol", sort=False):
        if g["date"].iloc[-1] != last_ts:
            continue  # not traded in the latest session (suspended or delisted)
        c = g["close"].to_numpy()
        # an unexplained jump (no parsed corporate action) is a data break: statistics never span it
        ratio = c[1:] / c[:-1]
        brk = np.flatnonzero((ratio < BREAK_LOW) | (ratio > BREAK_HIGH))
        first = int(brk[-1]) + 1 if len(brk) else 0
        hi, lo = g["high"].to_numpy()[max(first, len(c) - 252):], g["low"].to_numpy()[max(first, len(c) - 252):]
        row = {"symbol": s, "close": c[-1], "high52": float(np.nanmax(hi)), "low52": float(np.nanmin(lo)),
               "turnover": g["traded_value"].iloc[-1], "adv": float(np.nanmean(g["traded_value"].to_numpy()[-20:])),
               "vol_ratio": (g["volume"].iloc[-1] / np.nanmean(g["volume"].to_numpy()[-21:-1])) if len(g) > 21 else None,
               "avg_vol20": float(np.nanmean(g["volume"].to_numpy()[-20:])),
               "high20": float(np.nanmax(g["high"].to_numpy()[max(first, len(c) - 20):])),
               "low20": float(np.nanmin(g["low"].to_numpy()[max(first, len(c) - 20):]))}
        for k, n in {**LOOKBACK, "chg": 1}.items():
            row[k] = (c[-1] / c[-1 - n] - 1) * 100 if len(c) > n and c[-1 - n] and len(c) - 1 - n >= first else None
        out.append(row)
    return pd.DataFrame(out), str(last)


def _equities(con) -> set[str] | None:
    """Symbols in the NSE equity master (excludes ETFs and other EQ-series instruments); None if not ingested."""
    if not _table_exists(con, "securities"):
        return None
    return {r[0] for r in con.execute("SELECT symbol FROM securities").fetchall()} or None


def _names(con) -> dict[str, str]:
    names: dict[str, str] = {}
    if _table_exists(con, "securities"):
        names.update(dict(con.execute("SELECT symbol, name FROM securities").fetchall()))
    names.update({r[0]: r[1] for r in con.execute("SELECT symbol, name FROM instruments").fetchall()})
    return names


def _degrees(con) -> dict[str, int]:
    """Ecosystem links per listed company (industry classification edges excluded)."""
    rows = con.execute("""
        SELECT id, count(*) FROM (
            SELECT src_id AS id FROM relationships WHERE rel_type <> 'industry_member'
            UNION ALL SELECT dst_id FROM relationships WHERE rel_type <> 'industry_member')
        WHERE id LIKE 'NSE:%' GROUP BY id""").fetchall()
    return {r[0][4:]: int(r[1]) for r in rows}


def _pct_rank(rank, n) -> float | None:
    if rank is None or not n:
        return None
    return round((1 - (rank - 1) / n) * 100, 1)


def build_rows(con) -> dict:
    analyses = {a["payload"].get("symbol"): a["payload"] for a in repo.latest_analyses(con)}
    stats, as_of = market_stats(con)
    st = {r["symbol"]: r for r in stats.to_dict("records")} if len(stats) else {}
    names = _names(con)
    members: dict[str, set] = {}
    for idx, iid in con.execute("SELECT index_name, instrument_id FROM index_membership").fetchall():
        members.setdefault(iid.split(":", 1)[1], set()).add({"NIFTY 50": "N50", "NIFTY 100": "N100", "NIFTY 500": "N500"}.get(idx, idx))
    deg = _degrees(con)
    rows = []
    equities = _equities(con)
    syms = {x for x in st if equities is None or x in equities} | set(analyses)
    for sym in sorted(x for x in syms if not x.startswith("DUMMY")):  # NSE demerger placeholders, not companies
        a, m = analyses.get(sym) or {}, st.get(sym) or {}
        p, t = a.get("price") or {}, a.get("technicals") or {}
        f = a.get("fundamentals") or {}
        ra, mo = f.get("ratios") or {}, f.get("momentum") or {}
        sc = a.get("screen") or {}
        tags = sorted(members.get(sym, set()), key=lambda x: {"N50": 0, "N100": 1, "N500": 2}.get(x, 9))
        tags += [k[:2] for k in ("P1_MOM10", "P2_GROW20", "P3_COMBO10") if sc.get(k)]
        pick = lambda av, mv: _f(av) if _f(av) is not None else _f(mv)  # noqa: E731  analysis first, bhavcopy fallback
        rows.append({
            "symbol": sym, "name": a.get("name") or names.get(sym) or sym, "industry": a.get("industry"), "tags": tags,
            "coverage": "full" if a else "price",
            "ltp": pick(p.get("close"), m.get("close")), "chg": pick(p.get("change_1d_pct"), m.get("chg")),
            "r1w": pick(p.get("ret_1w_pct"), m.get("r1w")), "r1m": pick(p.get("ret_1m_pct"), m.get("r1m")),
            "r3m": pick(p.get("ret_3m_pct"), m.get("r3m")), "r6m": pick(p.get("ret_6m_pct"), m.get("r6m")), "r1y": _f(m.get("r1y")),
            "high52": pick(p.get("high_52w"), m.get("high52")), "low52": pick(p.get("low_52w"), m.get("low52")),
            "from_high": pick(p.get("pct_from_52w_high"), ((m["close"] / m["high52"] - 1) * 100) if m.get("high52") else None),
            "mcap": _f(f.get("market_cap")),
            "pe": _mv(ra.get("pe")), "pb": _mv(ra.get("pb")), "ps": _mv(ra.get("ps")), "ev_ebitda": _mv(ra.get("ev_ebitda")),
            "roe": _mv(ra.get("roe")), "roce": _mv(ra.get("roce")), "op_margin": _mv(ra.get("op_margin")),
            "net_margin": _mv(ra.get("net_margin")), "de": _mv(ra.get("debt_equity")), "fcf_yield": _mv(ra.get("fcf_yield")),
            "rev_yoy": _mv(mo.get("revenue_yoy")), "ni_yoy": _mv(mo.get("net_income_yoy")), "margin_chg": _mv(mo.get("op_margin_change_bps")),
            "rsi": _f(t.get("rsi14")), "trend": t.get("trend"), "vol_ratio": pick(t.get("vol_ratio"), m.get("vol_ratio")),
            "adv": pick(t.get("adv20_value"), m.get("adv")), "turnover": _f(m.get("turnover")), "atr_pct": _f(t.get("atr_pct")),
            "mom": _f(t["mom_126_21"] * 100) if _f(t.get("mom_126_21")) is not None else None,
            "mom_pct": _pct_rank(sc.get("mom_rank"), sc.get("mom_n")), "rev_pct": _pct_rank(sc.get("rev_rank"), sc.get("rev_n")),
            "score": _f((a.get("score") or {}).get("total")), "setup": a.get("status"),
            "rr": _f((a.get("plan") or {}).get("reward_risk_net")), "links": deg.get(sym, 0), "notes": len(a.get("data_flags") or []),
        })
    analysis_as_of = max((a.get("as_of") or "" for a in analyses.values()), default="") or None
    return {"rows": rows, "as_of": max(filter(None, [as_of, analysis_as_of]), default=None), "analyses": analyses}


def universe() -> dict:
    """Cached rows; rebuilt when the database file changes."""
    path: Path = db_path()
    wal = path.with_name(path.name + ".wal")
    key = (str(path), path.stat().st_mtime if path.exists() else None, wal.stat().st_mtime if wal.exists() else None)
    with _lock:
        if _cache.get("key") == key:
            return _cache["value"]
    with connect(read_only=True) as con:
        value = build_rows(con)
    with _lock:
        _cache.update(key=key, value=value)
    return value


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def json_safe(obj):
    """Recursively replace NaN/inf with None and stringify non-JSON scalars (dates, timestamps)."""
    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [json_safe(v) for v in obj]
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if obj is None or isinstance(obj, (str, int, bool)):
        return obj
    if isinstance(obj, np.generic):
        return json_safe(obj.item())
    if obj is pd.NaT:
        return None
    return str(obj)
