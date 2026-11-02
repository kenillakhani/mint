"""Trade ideas: everything actionable right now, each with its trade plan (when a rule defines one) and the evidence
behind that kind of signal.

Families (most to least specific):
  setup     the breakout / pullback rules (`setups.evaluate`, the backtested code) on today's provisional bar when the
            session is live, else on the last stored close; entry / stop / targets / net R:R from the rule
  watch     the same rules with one condition missing: coiling under a tight base, or resting on support
  catalyst  material exchange filings and headlines from the last 48 h (results, orders, M&A, capital, ratings),
            with today's price reaction
  trigger   facts about today's session vs prior ones (52-week high, gap, volume surge, 20-day breakdown)
  screen    today's members of the pre-registered momentum / revenue-growth portfolios (the tested signals)

Evidence verdicts come from stored runs only: backtests for the setup rules, the out-of-sample portfolio runs for
the screens; everything else is labelled untested. Nothing here estimates a price; levels come from rule code.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pandas as pd

from mint.analytics import setups, signals
from mint.analytics.technicals import compute_indicators

CATALYSTS = {"financial_results": "Results", "order_win": "Order win", "acquisition_or_merger": "M&A",
             "capital_raise": "Capital raise", "credit_rating": "Rating action"}
SCREENS = {"P1": ("momentum", "Top 10% by 6-month momentum (skipping the last month)", "P1_MOM10"),
           "P2": ("growth", "Top 20% by revenue growth, latest quarter vs a year ago", "P2_GROW20"),
           "P3": ("combo", "Top 10% on momentum and revenue growth combined", "P3_COMBO10")}
ROUNDUP_SYMBOLS = 3
RANK = {"setup": 0, "watch": 1, "catalyst": 2, "trigger": 3, "screen": 4}
TAIL = 320  # bars per stock for live evaluation (SMA200 + 52-week window + slack)

_lock = threading.Lock()
_frames: dict = {}


def load_frames(con, key) -> dict[str, pd.DataFrame]:
    """Recent stored daily bars per NIFTY 500 symbol (Yahoo split-adjusted, the analysis input), cached by key."""
    with _lock:
        if _frames.get("key") == key:
            return _frames["value"]
    start = con.execute("SELECT max(date) - INTERVAL 500 DAY FROM price_bars WHERE source = 'yahoo'").fetchone()[0]
    df = con.execute("SELECT instrument_id, date, open, high, low, close, volume FROM price_bars WHERE source = 'yahoo' "
                     "AND date >= ? ORDER BY instrument_id, date", [start]).df()
    out = {}
    for iid, g in df.groupby("instrument_id", sort=False):
        f = g.set_index(pd.DatetimeIndex(pd.to_datetime(g["date"])))[["open", "high", "low", "close", "volume"]].astype(float)
        out[iid.split(":", 1)[1]] = f.tail(TAIL)
    with _lock:
        _frames.update(key=key, value=out)
    return out


def evidence(con) -> dict:
    from mint.backtest.portfolio_runner import latest_run
    from mint.backtest.runner import latest_evidence
    ev = {"untested": {"verdict": "untested", "label": "Not backtested. A fact to investigate, not a tested signal."}}
    for s in ("breakout", "pullback"):
        e = latest_evidence(con, s)
        if not e:
            ev[s] = {"verdict": "untested", "label": "No backtest run yet."}
            continue
        g = e["signal"]
        lo, hi = g["expectancy_ci95"]
        ev[s] = {"verdict": "edge" if lo > 0 else "no_edge",
                 "label": f"Backtest, {g['months']} months: {g['n']} trades, {g['win_rate']:.0%} winners, average "
                          f"{g['expectancy_r']:+.2f}R per trade (95% CI {lo:+.2f} to {hi:+.2f}).",
                 "link": f"/lab/backtests/{e['run_id']}"}
    run = latest_run(con)
    ex = ((run or {}).get("universes") or {}).get("ex100") or {}
    for tag, (key, _, pid) in SCREENS.items():
        x = ((ex.get(pid) or {}).get("excess_vs_ew") or {}).get("all")
        if not x:
            ev[key] = {"verdict": "untested", "label": "No portfolio run yet."}
            continue
        lo = x["ci95_pct"][0]
        ev[key] = {"verdict": "edge" if lo > 0 else "no_edge",
                   "label": f"Pre-registered test on 400 independent stocks: {x['mean_excess_pct']:+.2f}% per month over "
                            f"an equal-weight universe after costs (t {x['t_stat']:.1f}, {x['n']} periods).",
                   "link": "/lab/portfolio"}
    return ev


def filter_label(failures: list[str]) -> str | None:
    """Short name for why a setup sits below the research filter (risk.apply_risk wording)."""
    if not failures:
        return None
    names = ["R:R below minimum" if "reward/risk" in f else "Low liquidity" if "traded value" in f else "Filtered" for f in failures]
    return " · ".join(dict.fromkeys(names))


def setup_detail(p, live: bool) -> str:
    """One plain sentence from the rule's own inputs."""
    x = p.inputs or {}
    verb = "Trading" if live else "Closed"
    if p.setup == "breakout" and "breakout_level" in x:
        return (f"{verb} above the 20-day base high {x['breakout_level']:,.2f} on {x['vol_ratio']:.1f}x average volume; "
                f"the base was {x['base_width_pct']:.1f}% wide")
    if p.setup == "pullback" and "swing_low" in x:
        return (f"Bouncing in an uptrend {x['distance_atr']:.1f} ATR from its 20/50-day average, RSI {x['rsi14']:.0f}; "
                f"stop goes under the recent swing low {x['swing_low']:,.2f}")
    return p.rationale[0] if p.rationale else ""


def _plan(p) -> dict:
    return {"setup": p.setup, "status": p.status.value, "entry": p.entry, "stop": p.stop,
            "filter_label": filter_label(p.filter_failures),
            "targets": [{"price": t.price, "method": t.method, "structural": t.structural} for t in p.targets],
            "rr_net": p.reward_risk_net, "rr_gross": p.reward_risk_gross, "upside_pct": p.upside_pct,
            "downside_pct": p.downside_pct, "filter_failures": p.filter_failures, "rationale": p.rationale,
            "failure_modes": p.failure_modes[:3]}


def build(con, quotes: dict, news: list[dict], rows: list[dict], cfg: dict, frames_key=None) -> dict:
    sig_cfg = cfg.get("signals") or {}
    watch_atr = sig_cfg.get("breakout_watch_atr", 1.0)
    by_sym = {r["symbol"]: r for r in rows}
    frames = load_frames(con, frames_key)
    last_stored = max((f.index[-1].date() for f in frames.values() if len(f)), default=None)
    q_as_of = max((str(q.get("as_of")) for q in quotes.values() if q.get("as_of")), default=None)
    live = signals.is_session_live(q_as_of, last_stored)
    session = signals.quote_date({"as_of": q_as_of}) if live else last_stored
    ideas: list[dict] = []

    def base(sym: str, kind: str, signal: str, direction: str, title: str, detail: str, ev: str, **kw) -> dict:
        r = by_sym.get(sym) or {}
        q = quotes.get(sym) or {}
        return {"id": f"{kind}:{signal}:{sym}" + (f":{kw['news_id']}" if kw.get("news_id") else ""), "symbol": sym,
                "name": r.get("name") or q.get("name") or sym, "industry": r.get("industry"), "kind": kind,
                "signal": signal, "direction": direction, "title": title, "detail": detail, "evidence": ev,
                "ltp": q.get("ltp") if q.get("ltp") is not None else r.get("ltp"),
                "chg": q.get("pct_change") if q.get("pct_change") is not None else r.get("chg"),
                "mcap": r.get("mcap"), "live": live and sym in quotes, "plan": None, **kw}

    # setups and watches: the rule code on the provisional frame
    for sym, bars in frames.items():
        frame, is_live = signals.provisional_frame(bars, quotes.get(sym) if live else None)
        if len(frame) < setups.MIN_BARS:
            continue
        ind = compute_indicators(frame)
        p = setups.evaluate(ind, cfg["setups"], cfg["risk"])
        spark = [round(float(x), 2) for x in frame["close"].tail(40)]
        if p.setup in ("breakout", "pullback") and p.status.value in ("qualifying", "below_threshold"):
            title = "Breakout" if p.setup == "breakout" else "Pullback in uptrend"
            detail = setup_detail(p, is_live)
            it = base(sym, "setup", p.setup, "long", title, detail, p.setup, spark=spark)
            it["plan"] = _plan(p)
            it["qualifying"] = p.status.value == "qualifying"
            it["provisional"] = is_live
            ideas.append(it)
            continue
        w = signals.breakout_watch(ind, cfg["setups"]["breakout"], watch_atr)
        if w:
            where = (f"At its 20-day base high {w['level']:,.2f}" if w["distance_pct"] < 0.15
                     else f"{w['distance_pct']:.1f}% below its 20-day base high {w['level']:,.2f}")
            ideas.append(base(sym, "watch", "near_breakout", "long", "Coiling near breakout",
                              f"{where}; tight {w['base_width_pct']:.1f}% base above the 50-day average", "breakout",
                              spark=spark, watch=w, trigger_level=w["level"]))
            continue
        s = signals.support_watch(ind, cfg["setups"]["pullback"])
        if s:
            ideas.append(base(sym, "watch", "at_support", "long", f"Resting on {s['support_ma']} support",
                              f"Uptrend holding its {s['support_ma'][3:]}-day average {s['support']:,.2f}, RSI {s['rsi']:.0f}; "
                              f"becomes a pullback setup on a close above {s['trigger_above']:,.2f}", "pullback",
                              spark=spark, watch=s, trigger_level=s["trigger_above"]))

    # live session facts, against prior sessions
    if live and quotes:
        from mint.web.universe import market_stats
        prior, _ = market_stats(con, sessions=260, before=session)
        pr = {r["symbol"]: r for r in prior.to_dict("records")} if len(prior) else {}
        for sym, q in quotes.items():
            p0 = pr.get(sym)
            if not p0 or sym.startswith("DUMMY"):
                continue
            ctx = {"prev_close": p0.get("close"), "high52": p0.get("high52"), "low20": p0.get("low20"),
                   "avg_vol20": p0.get("avg_vol20")}
            for t in signals.price_triggers(q, ctx, {"gap_pct": sig_cfg.get("gap_pct", 3.0),
                                                     "volume_multiple": sig_cfg.get("volume_multiple", 1.5)}):
                title = {"new_52w_high": "New 52-week high", "gap_up": "Gap up", "gap_down": "Gap down",
                         "volume_surge": "Volume surge", "breakdown_20d": "20-day breakdown"}[t["signal"]]
                ideas.append(base(sym, "trigger", t["signal"], t["direction"], title, t["detail"], "untested",
                                  trigger_level=t.get("level"), value=t.get("value"),
                                  spark=[round(float(x), 2) for x in frames[sym]["close"].tail(40)] if sym in frames else None))

    # catalysts: the latest material item per (symbol, category) in the last 48 hours
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    seen: set = set()
    for n in news:
        cat = n.get("category")
        if cat not in CATALYSTS or not n.get("symbols") or not n.get("published_at"):
            continue
        if len(n["symbols"]) >= ROUNDUP_SYMBOLS:  # "Q2 results today: ITC, Marico, UPL..." is a schedule, not a catalyst
            continue
        t = pd.Timestamp(n["published_at"])
        if (t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")) < cutoff:
            continue
        for sym in n["symbols"]:
            if (sym, cat) in seen:
                continue
            seen.add((sym, cat))
            ideas.append(base(sym, "catalyst", cat, "neutral", CATALYSTS[cat], n["title"], "untested",
                              news_id=n["news_id"], url=n.get("url"), published_at=n["published_at"],
                              source=n.get("source_label") or n.get("source"),
                              spark=[round(float(x), 2) for x in frames[sym]["close"].tail(40)] if sym in frames else None))

    # the tested screens
    for r in rows:
        tags = [t for t in r.get("tags") or [] if t in SCREENS]
        if not tags:
            continue
        key, detail, _ = SCREENS["P3" if "P3" in tags else tags[0]]
        names = {"P1": "Momentum", "P2": "Revenue growth", "P3": "Momentum + growth"}
        ideas.append(base(r["symbol"], "screen", key, "long", " · ".join(names[t] for t in tags), detail, key,
                          screens=tags, mom_pct=r.get("mom_pct"), rev_pct=r.get("rev_pct"),
                          spark=[round(float(x), 2) for x in frames[r["symbol"]]["close"].tail(40)] if r["symbol"] in frames else None))

    def sort_key(i: dict):
        k = RANK[i["kind"]]
        if i["kind"] == "setup":
            return (k, 0 if i.get("qualifying") else 1, -(i["plan"]["rr_net"] or 0))
        if i["kind"] == "watch":
            return (k, (i.get("watch") or {}).get("distance_atr", 9), 0)
        if i["kind"] == "catalyst":
            return (k, -pd.Timestamp(i["published_at"]).timestamp(), 0)
        return (k, -abs(i.get("chg") or 0), 0)
    ideas.sort(key=sort_key)
    counts: dict[str, int] = {}
    for i in ideas:
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    return {"as_of": q_as_of if live else (str(last_stored) if last_stored else None), "live": live,
            "session": str(session) if session else None, "ideas": ideas, "counts": counts, "evidence": evidence(con)}
