"""Point-in-time fundamental features from exchange filings (protocol: docs/hypotheses.md, iteration 4).

Each quarter's features are computed only from quarters disseminated no later than that quarter, and become
usable on the first session whose 15:30 IST close is at or after the filing's dissemination time. Features are
then forward-filled on the trading calendar until the next quarter becomes available.
"""

from __future__ import annotations

import math
from datetime import time

import numpy as np
import pandas as pd

from mint.backtest.factors import Panel

IST = "Asia/Kolkata"
CLOSE = time(15, 30)
QUARTER_GAP = (80, 100)


def effective_session(dates: pd.DatetimeIndex, disseminated: pd.Timestamp, entry_rule: bool = False) -> int | None:
    """Index of the first session at whose close a filing is known (dissemination at or before 15:30 IST that day).
    entry_rule=True instead returns the first session dated strictly AFTER the dissemination date (H6 entry)."""
    ts = pd.Timestamp(disseminated)
    ts = ts.tz_convert(IST) if ts.tzinfo else ts.tz_localize(IST)
    day = pd.Timestamp(ts.date())
    if entry_rule:
        i = dates.searchsorted(day, side="right")
    else:
        i = dates.searchsorted(day, side="left")
        if i < len(dates) and dates[i] == day and ts.time() > CLOSE:
            i += 1
    return int(i) if i < len(dates) else None


def _prior(q: pd.DataFrame, pe: pd.Timestamp, days: int, tol: int = 10) -> pd.Series | None:
    target = pe - pd.Timedelta(days=days)
    m = q[(q["period_end"] - target).abs() <= pd.Timedelta(days=tol)]
    return m.iloc[-1] if len(m) else None


def _growth(cur, base) -> float:
    if cur is None or base is None or pd.isna(cur) or pd.isna(base) or base <= 0:
        return math.nan
    return cur / base - 1


def quarterly_features(q: pd.DataFrame) -> pd.DataFrame:
    """q: one row per quarter with period_end, disseminated_at, revenue, net_income, operating_income,
    shares_outstanding. Returns per-quarter features using only information disseminated by that quarter's filing."""
    q = q.sort_values("period_end").reset_index(drop=True)
    q["period_end"] = pd.to_datetime(q["period_end"])
    out = []
    for i, r in q.iterrows():
        known = q[(q.index <= i) & (q["disseminated_at"] <= r["disseminated_at"])]
        ya = _prior(known, r["period_end"], 365)
        row = {"period_end": r["period_end"], "disseminated_at": r["disseminated_at"],
               "rev_yoy": _growth(r.get("revenue"), ya.get("revenue") if ya is not None else None),
               "ni_yoy": _growth(r.get("net_income"), ya.get("net_income") if ya is not None else None),
               "shares": r.get("shares_outstanding")}
        # seasonal differences of net income for SUE
        diffs = {}
        for _, k in known.iterrows():
            p4 = _prior(known, k["period_end"], 365)
            if p4 is not None and pd.notna(k.get("net_income")) and pd.notna(p4.get("net_income")):
                diffs[k["period_end"]] = k["net_income"] - p4["net_income"]
        cur = diffs.get(r["period_end"])
        hist = [diffs[p] for p in sorted(diffs) if p < r["period_end"]][-8:]
        sd = float(np.std(hist, ddof=1)) if len(hist) >= 4 else math.nan
        row["sue"] = cur / sd if cur is not None and sd and not math.isnan(sd) and sd > 0 else math.nan
        # trailing four consecutive quarters
        last4 = known[known["period_end"] <= r["period_end"]].tail(4)
        gaps = last4["period_end"].diff().dt.days.dropna()
        ok = len(last4) == 4 and gaps.between(*QUARTER_GAP).all()
        def ttm(col):
            return float(last4[col].sum()) if ok and col in last4 and last4[col].notna().all() else math.nan
        row["ttm_revenue"], row["ttm_net_income"], row["ttm_op_income"] = ttm("revenue"), ttm("net_income"), ttm("operating_income")
        rev = row["ttm_revenue"]
        row["ttm_op_margin"] = row["ttm_op_income"] / rev if rev and rev > 0 else math.nan
        row["ttm_net_margin"] = row["ttm_net_income"] / rev if rev and rev > 0 else math.nan
        out.append(row)
    return pd.DataFrame(out)


def split_factor(dates: pd.DatetimeIndex, actions: pd.DataFrame | None) -> pd.Series:
    """F_t = product of split ratios with ex-date after t (undoes Yahoo's retroactive split adjustment)."""
    f = pd.Series(1.0, index=dates)
    if actions is None or actions.empty:
        return f
    for _, a in actions[actions["action_type"] == "split"].iterrows():
        if a["value"] and a["value"] > 0:
            f[dates < pd.Timestamp(a["ex_date"])] *= float(a["value"])
    return f


QUARTER_FEATURES = ["rev_yoy", "ni_yoy", "sue", "ttm_op_margin", "ttm_net_margin", "ttm_net_income", "ttm_revenue", "shares"]


def add_to_panel(panel: Panel, quarters: dict[str, pd.DataFrame], actions: dict[str, pd.DataFrame],
                 snapshot_mcap: dict[str, float], gate_tolerance: float = 0.25) -> dict:
    """Adds daily point-in-time features to panel.f. Returns diagnostics incl. instruments failing the market-cap gate."""
    daily = {k: {} for k in QUARTER_FEATURES}
    diag = {"instruments_with_filings": 0, "mcap_gate_excluded": {}, "quarters": 0}
    for iid in panel.ids:
        q = quarters.get(iid)
        if q is None or q.empty:
            continue
        diag["instruments_with_filings"] += 1
        # Features are computed WITHIN one basis, then consolidated values are used where defined and standalone
        # values fill the rest (companies switched to quarterly consolidated reporting around FY2019-20).
        per_basis = []
        for basis, g in _by_basis(q):
            feats = quarterly_features(g)
            diag["quarters"] += len(feats)
            feats["eff"] = [effective_session(panel.dates, d) for d in feats["disseminated_at"]]
            feats = feats.dropna(subset=["eff"]).sort_values(["eff", "period_end"]).drop_duplicates("eff", keep="last")
            mask = pd.Series(False, index=panel.dates)
            mask.iloc[feats["eff"].astype(int).to_numpy()] = True
            series = {}
            for k in QUARTER_FEATURES:
                v = pd.Series(np.nan, index=panel.dates)
                v.iloc[feats["eff"].astype(int).to_numpy()] = feats[k].to_numpy(dtype=float)
                # carry forward from the latest quarter row; a newer quarter overrides even with NaN (no stale values)
                series[k] = _ffill_rows(v, mask)
            per_basis.append(series)
        for k in QUARTER_FEATURES:
            combined = per_basis[0][k]
            for other in per_basis[1:]:
                combined = combined.combine_first(other[k])
            daily[k][iid] = combined
    for k in QUARTER_FEATURES:
        panel.f[k] = pd.DataFrame(daily[k], index=panel.dates).reindex(columns=panel.ids)
    # market cap and yields
    mcap = {}
    for iid in panel.ids:
        f = split_factor(panel.dates, actions.get(iid))
        mcap[iid] = panel["close"][iid] * panel["shares"][iid] * f
    panel.f["mcap"] = pd.DataFrame(mcap, index=panel.dates)
    for iid in panel.ids:
        snap = snapshot_mcap.get(iid)
        series = panel.f["mcap"][iid].dropna()
        if snap and len(series):
            dev = abs(series.iloc[-1] / snap - 1)
            if dev > gate_tolerance:
                diag["mcap_gate_excluded"][iid] = round(float(dev), 3)
    excluded = list(diag["mcap_gate_excluded"])
    ey = panel["ttm_net_income"] / panel.f["mcap"]
    sy = panel["ttm_revenue"] / panel.f["mcap"]
    ey.loc[:, [c for c in excluded if c in ey]] = np.nan
    sy.loc[:, [c for c in excluded if c in sy]] = np.nan
    panel.f["earnings_yield"], panel.f["sales_yield"] = ey, sy
    # fm_composite: mean percentile rank of rev_yoy and ni_yoy among ELIGIBLE stocks with both values on each date
    elig = panel.eligible
    both = panel["rev_yoy"].notna() & panel["ni_yoy"].notna() & elig
    r1 = panel["rev_yoy"].where(both).rank(axis=1, pct=True)
    r2 = panel["ni_yoy"].where(both).rank(axis=1, pct=True)
    panel.f["fm_composite"] = (r1 + r2) / 2
    return diag


def _ffill_rows(values: pd.Series, mask: pd.Series) -> pd.Series:
    """Forward-fill from the latest quarter row even when that row's value is NaN (a newer quarter with an
    undefined feature must not let an older value persist)."""
    marker = pd.Series(np.where(mask, np.arange(len(mask)), np.nan), index=mask.index).ffill()
    out = pd.Series(np.nan, index=mask.index)
    has = marker.notna()
    out[has] = values.to_numpy()[marker[has].astype(int).to_numpy()]
    return out


def _by_basis(q: pd.DataFrame):
    """Yield (basis, rows) consolidated first; a frame without a basis column is one series."""
    if "basis" not in q.columns:
        yield None, q
        return
    for b in sorted(q["basis"].fillna("unknown").unique(), key=lambda b: b != "consolidated"):
        yield b, q[q["basis"].fillna("unknown") == b]


def sue_events(panel: Panel, quarters: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """H6 events: one per (instrument, quarter), SUE computed within one basis (consolidated preferred when its SUE
    is defined). Entry at the open of the first session dated after that filing's dissemination date."""
    rows = []
    for iid, q in quarters.items():
        if iid not in panel.ids or q is None or q.empty:
            continue
        seen = set()
        for basis, g in _by_basis(q):
            for r in quarterly_features(g).itertuples():
                if math.isnan(r.sue) or r.period_end in seen:
                    continue
                e = effective_session(panel.dates, r.disseminated_at, entry_rule=True)
                if e is None:
                    continue
                seen.add(r.period_end)
                rows.append({"instrument_id": iid, "event_date": pd.Timestamp(pd.Timestamp(r.disseminated_at).date()),
                             "entry_i": e, "surprise_pct": float(r.sue), "basis": basis})
    return pd.DataFrame(rows)
