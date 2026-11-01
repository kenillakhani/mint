"""Analysis job: for each instrument compute technicals, fundamentals, setup + trade plan, then
cross-sectional ranks and the composite score. Results are persisted to analysis_snapshots so the UI and
later reviews can see exactly what was flagged, when, and why.

`analyze_instrument` is a pure function of its inputs (no DB, no network) and is what the tests exercise.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

import pandas as pd

from mint.analytics import fundamentals as fa
from mint.analytics import scoring, setups
from mint.analytics.technicals import compute_indicators, trend_state
from mint.config import load_config
from mint.core.models import Instrument, Metric, SetupStatus
from mint.data import quality
from mint.pipeline.ingest import BENCHMARK_ID
from mint.storage import repo
from mint.storage.db import connect


def _f(x) -> float | None:
    return None if x is None or pd.isna(x) else float(x)


def _bars_frame(bars: pd.DataFrame) -> pd.DataFrame:
    df = bars.copy()
    df.index = pd.to_datetime(df["date"])
    return df[["open", "high", "low", "close", "volume"]].astype(float)


def next_and_last_earnings(earnings: pd.DataFrame, now: datetime) -> tuple[dict | None, dict | None]:
    if earnings is None or earnings.empty:
        return None, None
    e = earnings.copy()
    e["event_time"] = pd.to_datetime(e["event_time"], utc=True)
    future = e[e["event_time"] > now].sort_values("event_time")
    past = e[(e["event_time"] <= now) & e["eps_reported"].notna()].sort_values("event_time")
    nxt = future.iloc[0].to_dict() if not future.empty else None
    last = past.iloc[-1].to_dict() if not past.empty else None
    return nxt, last


SHARE_SCALE_LIMIT = 50  # splits/bonuses move share counts up to ~10x; a 50x jump is a mis-scaled filing value


def _implied_shares(fin: pd.DataFrame | None) -> dict:
    """period_end -> net income / EPS from the same filing (an identity independent of the filed share count)."""
    if fin is None or fin.empty:
        return {}
    q = fin[fin["period_type"] == "Q"]
    ni = q[q["metric"] == "net_income"].groupby("period_end")["value"].first()
    eps = q[q["metric"].isin(["eps_basic", "eps_diluted"])].sort_values("metric").groupby("period_end")["value"].first()
    out = {}
    for d, e in eps.items():
        n = ni.get(d)
        if n is not None and pd.notna(n) and pd.notna(e) and e != 0 and n / e > 0:
            out[d] = float(n / e)
    return out


def plausible_share_count(sh: pd.DataFrame, fin: pd.DataFrame | None = None) -> tuple[float | None, object, str | None]:
    """Latest filed share count that passes a sanity check. Returns (shares, period_end, data-flag note).

    XBRL filings sometimes carry share counts in the wrong unit, in either direction: SWANCORP's Jun-2026
    consolidated filing has 3.1e13 against 3.1e8 everywhere else, while FIVESTAR's whole history is 1e5x too large
    and only the latest filing is right. Either would inflate market cap, P/E and every valuation ratio by orders of
    magnitude. Primary check: net income / EPS from the same filing must agree within 2x (weighted-average shares and
    rounding stay well inside that). Without EPS, the count must agree within SHARE_SCALE_LIMIT x with the median of
    the filings before it."""
    vals = sh[sh["value"].notna() & (sh["value"] > 0)]
    if vals.empty:
        return None, None, None
    implied = _implied_shares(fin)
    skipped = []
    for i in range(len(vals) - 1, -1, -1):
        v, d = float(vals["value"].iloc[i]), vals["period_end"].iloc[i]
        ref, tol = implied.get(d), 2.0
        if ref is None:
            prior = vals["value"].iloc[max(0, i - 4):i]
            ref = float(prior.median()) if not prior.empty else (float(vals["value"].iloc[i + 1:i + 5].median()) if i + 1 < len(vals) else None)
            tol = SHARE_SCALE_LIMIT
        if ref is None or pd.isna(ref) or 1 / tol <= v / ref <= tol:
            note = f"filed share count for {', '.join(skipped)} looks mis-scaled; market cap uses {d}" if skipped else None
            return v, d, note
        skipped.append(str(pd.Timestamp(d).date()))
    return None, None, "filed share counts fail the net income / EPS check; market cap not computed"


def analyze_instrument(inst: Instrument, bars: pd.DataFrame, bench_close: pd.Series | None, fin: pd.DataFrame,
                       earnings: pd.DataFrame, snapshot: dict, cfg: dict, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    out: dict[str, Any] = {"instrument_id": inst.instrument_id, "symbol": inst.symbol, "name": inst.name,
                           "industry": inst.industry, "data_flags": []}
    if bars.empty:
        out.update(status=SetupStatus.INCOMPLETE.value, as_of=None, data_flags=["no price data"])
        return out
    bars, _ = quality.drop_placeholder_bars(bars)  # also protects data stored before this rule existed
    out["data_flags"] += quality.price_discontinuities(bars)
    df = _bars_frame(bars)
    ind = compute_indicators(df, bench_close)
    last = ind.iloc[-1]
    slope = _f(ind["sma200"].iloc[-1] - ind["sma200"].iloc[-21]) if len(ind) > 21 else None
    state = trend_state(last, slope)
    out["as_of"] = ind.index[-1].date().isoformat()
    out["price"] = {
        "close": _f(last["close"]), "change_1d_pct": _f(ind["close"].pct_change().iloc[-1] * 100),
        "ret_1w_pct": _f(last["ret_5"] * 100), "ret_1m_pct": _f(last["ret_21"] * 100),
        "ret_3m_pct": _f(last["ret_63"] * 100), "ret_6m_pct": _f(last["ret_126"] * 100),
        "high_52w": _f(last["high_252"]), "low_52w": _f(last["low_252"]),
        "pct_from_52w_high": _f((last["close"] / last["high_252"] - 1) * 100) if pd.notna(last["high_252"]) else None,
    }
    out["technicals"] = {k: _f(last.get(k)) for k in ("sma20", "sma50", "sma200", "rsi14", "atr14", "macd", "signal",
                                                       "hist", "vol_ratio", "adv20_value", "rs_63", "rs_126",
                                                       "mom_126_21")}
    out["technicals"]["trend"] = state
    out["technicals"]["atr_pct"] = _f(last["atr14"] / last["close"] * 100) if pd.notna(last["atr14"]) else None

    # Fundamentals: exchange filings first, aggregator fills gaps; disagreements are surfaced
    recon = fa.reconcile_sources(fin)
    fin = fa.prefer_sources(fa.consistent_basis(fin))
    if recon["conflicts"]:
        out["data_flags"].append(f"NSE filings vs Yahoo differ >2% on {len(recon['conflicts'])} of {recon['compared']} "
                                 f"quarterly values (filings used)")
    mcap = _f(snapshot.get("market_cap")) if snapshot else None
    mcap_source = "yahoo snapshot" if mcap else None
    if mcap is None and not fin.empty:
        # latest filed share count x latest close (current prices carry no retroactive split adjustment)
        sh = fin[(fin["metric"] == "shares_outstanding") & (fin["period_type"] == "Q")].sort_values("period_end")
        shares, period, note = plausible_share_count(sh, fin)
        if shares is not None:
            mcap = shares * float(last["close"])
            mcap_source = f"filing shares ({period}) x close"
        if note:
            out["data_flags"].append(note)
    is_fin = fa.is_financial_industry(inst.industry)
    ratios = fa.key_ratios(fin, mcap, is_financial=is_fin) if not fin.empty else {}
    momentum = fa.latest_quarter_momentum(fin) if not fin.empty else {}
    qt = fa.quarterly_table(fin) if not fin.empty else pd.DataFrame()
    out["fundamentals"] = {
        "market_cap": mcap, "market_cap_source": mcap_source, "is_financial": is_fin,
        "ratios": {k: m.model_dump() for k, m in ratios.items()},
        "momentum": {k: m.model_dump() for k, m in momentum.items()},
        "quarters": qt.head(8).to_dict("records") if not qt.empty else [],
        "pit_coverage": _pit_coverage(fin),
        "basis": sorted(fin["basis"].unique().tolist()) if not fin.empty else [],
        "sources": _source_mix(fin),
        "reconciliation": recon,
    }
    if fin.empty:
        out["data_flags"].append("no fundamentals")
    nxt, lst = next_and_last_earnings(earnings, now)
    out["earnings"] = {
        "next": {"time": str(nxt["event_time"]), "eps_estimate": _f(nxt.get("eps_estimate"))} if nxt else None,
        "last": {"time": str(lst["event_time"]), "eps_reported": _f(lst.get("eps_reported")),
                 "eps_estimate": _f(lst.get("eps_estimate")), "surprise_pct": _f(lst.get("surprise_pct"))} if lst else None,
    }

    # Setup + plan
    next_event = None
    if nxt is not None and (pd.Timestamp(nxt["event_time"]) - pd.Timestamp(now)).days <= 56:
        next_event = f"earnings expected {pd.Timestamp(nxt['event_time']).date()}"
    plan = setups.evaluate(ind, cfg["setups"], cfg["risk"], next_event)
    out["plan"] = plan.model_dump(mode="json")
    out["status"] = plan.status.value

    # Score inputs that do not need the cross-section
    days_since = (now - pd.Timestamp(lst["event_time"])).days if lst else None
    out["_score_parts"] = {
        "fundamental_quality": scoring.fundamental_quality(ratios),
        "earnings_surprise": scoring.earnings_surprise(_f(lst.get("surprise_pct")) if lst else None, days_since),
        "trend": scoring.trend(state, out["price"]["pct_from_52w_high"]),
        "setup": scoring.setup(plan, cfg["risk"]["min_reward_risk"]),
        "liquidity": scoring.liquidity(_f(last.get("adv20_value"))),
    }
    out["_pe"] = ratios["pe"].value if ratios.get("pe") is not None and ratios["pe"].ok else None
    return out


def _source_mix(fin: pd.DataFrame) -> dict:
    """How many quarterly periods come from each source after precedence (shown on the company page)."""
    if fin.empty or "source" not in fin.columns:
        return {}
    q = fin[fin["period_type"] == "Q"].drop_duplicates(["period_end", "source"])
    return {str(k): int(v) for k, v in q["source"].value_counts().items()}


def _pit_coverage(fin: pd.DataFrame) -> dict:
    if fin.empty:
        return {"periods": 0, "with_available_at": 0}
    p = fin.drop_duplicates(["period_end", "period_type"])
    return {"periods": int(len(p)), "with_available_at": int(p["available_at"].notna().sum())}


def finalize(results: list[dict], cfg: dict) -> list[dict]:
    """Cross-sectional components (relative strength percentile, P/E vs industry peers) + composite score."""
    # fundamental_momentum = percentile of revenue YoY (tested form, H5r; user decision 2026-11-01)
    def _rev(r):
        return ((r.get("fundamentals") or {}).get("momentum") or {}).get("revenue_yoy")
    rev_pct = scoring.percentile_ranks({r["instrument_id"]: (_rev(r) or {}).get("value") for r in results})
    # relative_strength = percentile of 126-session momentum skipping the last 21 sessions (tested form, H1r)
    rs = scoring.percentile_ranks({r["instrument_id"]: (r.get("technicals") or {}).get("mom_126_21") for r in results})
    by_ind: dict[str, dict[str, float | None]] = {}
    for r in results:
        by_ind.setdefault(r.get("industry") or "?", {})[r["instrument_id"]] = r.get("_pe")
    universe_pe = scoring.percentile_ranks({r["instrument_id"]: r.get("_pe") for r in results})
    for r in results:
        iid = r["instrument_id"]
        parts = dict(r.pop("_score_parts", {}))
        pe = r.pop("_pe", None)
        peers = by_ind.get(r.get("industry") or "?", {})
        if sum(v is not None for v in peers.values()) >= 3:
            pe_pct, label = scoring.percentile_ranks(peers).get(iid), f"{r.get('industry')} peers in universe"
        else:
            pe_pct, label = universe_pe.get(iid), "the whole universe (too few industry peers)"
        rev = _rev(r)
        parts["fundamental_momentum"] = scoring.fundamental_momentum(rev_pct.get(iid), Metric(**rev) if rev else None)
        parts["relative_strength"] = scoring.relative_strength(rs.get(iid), (r.get("technicals") or {}).get("mom_126_21"))
        parts["valuation"] = scoring.valuation(pe_pct if pe is not None else None, pe, label)
        comp = scoring.composite(parts, cfg["scoring"]["weights"], cfg["scoring"].get("min_coverage", 0.5))
        r["score"] = comp.model_dump()
    _screen(results, cfg, rs, rev_pct)
    order = {"qualifying": 0, "below_threshold": 1, "no_setup": 2, "incomplete": 3}
    return sorted(results, key=lambda r: (order.get(r.get("status"), 9), -((r.get("score") or {}).get("total") or 0)))


def _screen(results: list[dict], cfg: dict, mom_pct: dict, rev_pct: dict) -> None:
    """Membership in the pre-registered portfolios (docs/hypotheses.md, iteration 6), applied to today's data:
    eligible = ADV20 >= risk.min_adv_inr and complete history; P1 top 10% by mom_126_21, P2 top 20% by revenue YoY,
    P3 top 10% by the mean of the two percentiles (both required). Percentiles are among eligible stocks."""
    min_adv = cfg["risk"]["min_adv_inr"]
    def val(r, key):
        if key == "mom":
            return (r.get("technicals") or {}).get("mom_126_21")
        return ((((r.get("fundamentals") or {}).get("momentum") or {}).get("revenue_yoy")) or {}).get("value")
    elig = [r for r in results if r.get("status") != "incomplete"
            and ((r.get("technicals") or {}).get("adv20_value") or 0) >= min_adv]
    def top(key, frac):
        vals = sorted(((val(r, key), r["instrument_id"]) for r in elig if val(r, key) is not None), reverse=True)
        k = max(1, int(round(len(vals) * frac))) if vals else 0
        return {iid for _, iid in vals[:k]}, {iid: (n + 1) for n, (_, iid) in enumerate(vals)}, len(vals)
    p1, mom_rank, n_mom = top("mom", 0.10)
    p2, rev_rank, n_rev = top("rev", 0.20)
    both = [r for r in elig if val(r, "mom") is not None and val(r, "rev") is not None]
    mp = scoring.percentile_ranks({r["instrument_id"]: val(r, "mom") for r in both})
    rp = scoring.percentile_ranks({r["instrument_id"]: val(r, "rev") for r in both})
    combo = sorted((((mp[r["instrument_id"]] + rp[r["instrument_id"]]) / 2, r["instrument_id"]) for r in both
                    if mp.get(r["instrument_id"]) is not None and rp.get(r["instrument_id"]) is not None), reverse=True)
    p3 = {iid for _, iid in combo[:max(1, int(round(len(combo) * 0.10)))]} if combo else set()
    combo_score = {iid: s for s, iid in combo}
    eligible_ids = {r["instrument_id"] for r in elig}
    for r in results:
        iid = r["instrument_id"]
        r["screen"] = {"eligible": iid in eligible_ids, "mom_rank": mom_rank.get(iid), "mom_n": n_mom,
                       "rev_rank": rev_rank.get(iid), "rev_n": n_rev, "combo_pct": combo_score.get(iid),
                       "P1_MOM10": iid in p1, "P2_GROW20": iid in p2, "P3_COMBO10": iid in p3}


def run_analysis(index_name: str | None = None, now: datetime | None = None) -> list[dict]:
    cfg = load_config()
    index_name = index_name or cfg["universe"]["index"]
    now = now or datetime.now(timezone.utc)
    with connect(read_only=True) as con:
        insts = repo.instruments(con, index_name)
        bench = repo.bars(con, BENCHMARK_ID)
        bench_close = pd.Series(bench["close"].values, index=pd.to_datetime(bench["date"])) if not bench.empty else None
        inputs = [(i, repo.bars(con, i.instrument_id), repo.financials(con, i.instrument_id),
                   repo.earnings(con, i.instrument_id), repo.latest_snapshot(con, i.instrument_id)) for i in insts]
    results = [analyze_instrument(i, b, bench_close, f, e, s, cfg, now) for i, b, f, e, s in inputs]
    results = finalize(results, cfg)
    with connect() as con:
        for r in results:
            repo.save_analysis(con, r["instrument_id"], r.get("as_of") or date.today().isoformat(), r.get("status"),
                               (r.get("score") or {}).get("total"), r)
    return results
