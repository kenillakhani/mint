"""Fundamental metrics with explicit validity rules.

Input: long-format financial rows for ONE instrument with columns
    period_end (date), period_type ('Q'|'A'), metric (canonical name), value (float)
Canonical metric names are defined in mint.data.normalize.CANONICAL_METRICS.

Definitions (documented in docs/metrics.md):
    TTM x            = sum of the 4 most recent consecutive quarters (gaps -> unavailable, never interpolated)
    YoY growth       = x_t / x_{same quarter last year} - 1; undefined when the base is <= 0
    ROE              = FY net income / average(opening, closing) shareholders' equity
    ROCE             = FY EBIT / (total assets - current liabilities), closing balance
    Debt/Equity      = total debt / shareholders' equity (closing)
    Interest cover   = EBIT / interest expense
    P/E              = market cap / TTM net income (falls back to latest FY, labelled)
    EV               = market cap + total debt - cash & equivalents (minority interest not deducted; v1)
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from mint.core.models import Metric, MetricStatus

QUARTER_GAP_DAYS = (80, 100)


def wide(fin: pd.DataFrame, period_type: str) -> pd.DataFrame:
    """Pivot to one row per period_end (ascending), one column per metric."""
    sub = fin[fin["period_type"] == period_type]
    if sub.empty:
        return pd.DataFrame()
    w = sub.pivot_table(index="period_end", columns="metric", values="value", aggfunc="last")
    w.index = pd.to_datetime(w.index)
    return w.sort_index()


def _num(x) -> float | None:
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(f) else f


def safe_ratio(name: str, num, den, *, unit: str = "ratio", positive_den: bool = True,
               den_label: str = "denominator", period: str | None = None, scale: float = 1.0) -> Metric:
    n, d = _num(num), _num(den)
    inputs = {"numerator": n, "denominator": d}
    if n is None or d is None:
        missing = "numerator" if n is None else den_label
        return Metric.missing(name, f"{missing} not available", inputs=inputs, period=period, unit=unit)
    if d == 0:
        return Metric.missing(name, f"{den_label} is zero", MetricStatus.UNDEFINED, inputs=inputs, period=period, unit=unit)
    if positive_den and d < 0:
        return Metric.missing(name, f"{den_label} is negative ({d:,.0f}); ratio not meaningful",
                              MetricStatus.UNDEFINED, inputs=inputs, period=period, unit=unit)
    return Metric(name=name, value=n / d * scale, unit=unit, inputs=inputs, period=period)


def growth(name: str, current, base, period: str | None = None) -> Metric:
    c, b = _num(current), _num(base)
    inputs = {"current": c, "base": b}
    if c is None or b is None:
        return Metric.missing(name, "comparison period not available", inputs=inputs, period=period, unit="pct")
    if b <= 0:
        return Metric.missing(name, f"base period value is {'zero' if b == 0 else 'negative'}; growth % not meaningful",
                              MetricStatus.UNDEFINED, inputs=inputs, period=period, unit="pct")
    return Metric(name=name, value=(c / b - 1) * 100, unit="pct", inputs=inputs, period=period)


def find_prior_year_period(index: pd.DatetimeIndex, period_end: pd.Timestamp, tolerance_days: int = 10) -> pd.Timestamp | None:
    target = period_end - pd.DateOffset(years=1)
    candidates = [p for p in index if abs((p - target).days) <= tolerance_days]
    return candidates[0] if candidates else None


def find_prior_quarter(index: pd.DatetimeIndex, period_end: pd.Timestamp) -> pd.Timestamp | None:
    lo, hi = QUARTER_GAP_DAYS
    candidates = [p for p in index if lo <= (period_end - p).days <= hi]
    return candidates[-1] if candidates else None


def ttm(q: pd.DataFrame, metric: str) -> Metric:
    """Sum of the latest four consecutive quarters. Reports the exact gap instead of guessing."""
    name = f"{metric}_ttm"
    if q.empty or metric not in q.columns:
        return Metric.missing(name, "no quarterly data")
    s = q[metric].dropna()
    if len(s) < 4:
        return Metric.missing(name, f"only {len(s)} quarters available")
    last4 = s.iloc[-4:]
    dates = list(last4.index)
    lo, hi = QUARTER_GAP_DAYS
    for a, b in zip(dates, dates[1:]):
        gap = (b - a).days
        if not lo <= gap <= hi:
            missing = (a + timedelta(days=92)).date()
            return Metric.missing(name, f"gap in quarterly series between {a.date()} and {b.date()} "
                                        f"(quarter ending ~{missing} missing at source)")
    period = f"TTM to {dates[-1].date()}"
    return Metric(name=name, value=float(last4.sum()), period=period, inputs={str(d.date()): float(v) for d, v in last4.items()})


def quarterly_table(fin: pd.DataFrame) -> pd.DataFrame:
    """One row per quarter with levels, margins and growth; growth uses the matched comparable period."""
    q = wide(fin, "Q")
    if q.empty:
        return q
    rows = []
    for pe in q.index:
        r = q.loc[pe]
        rev, ni, op = r.get("revenue"), r.get("net_income"), r.get("operating_income")
        py = find_prior_year_period(q.index, pe)
        pq = find_prior_quarter(q.index, pe)
        row = {
            "period_end": pe.date(),
            "revenue": _num(rev),
            "operating_income": _num(op),
            "net_income": _num(ni),
            "eps_diluted": _num(r.get("eps_diluted")),
            "op_margin_pct": safe_ratio("op_margin", op, rev, unit="pct", scale=100, den_label="revenue").value,
            "net_margin_pct": safe_ratio("net_margin", ni, rev, unit="pct", scale=100, den_label="revenue").value,
            "unusual_items": _num(r.get("unusual_items")),
            "revenue_yoy_pct": growth("revenue_yoy", rev, q.loc[py].get("revenue") if py is not None else None).value,
            "net_income_yoy_pct": growth("ni_yoy", ni, q.loc[py].get("net_income") if py is not None else None).value,
            "revenue_qoq_pct": growth("revenue_qoq", rev, q.loc[pq].get("revenue") if pq is not None else None).value,
        }
        rows.append(row)
    return pd.DataFrame(rows).sort_values("period_end", ascending=False).reset_index(drop=True)


def latest_quarter_momentum(fin: pd.DataFrame) -> dict[str, Metric]:
    """YoY growth and margin change for the most recent quarter with a valid comparable."""
    q = wide(fin, "Q")
    out: dict[str, Metric] = {}
    if q.empty:
        for k in ("revenue_yoy", "net_income_yoy", "op_margin_change_bps"):
            out[k] = Metric.missing(k, "no quarterly data")
        return out
    pe = q.index[-1]
    py = find_prior_year_period(q.index, pe)
    label = f"Q ending {pe.date()} vs {py.date() if py is not None else 'n/a'}"
    cur, base = q.loc[pe], (q.loc[py] if py is not None else pd.Series(dtype=float))
    out["revenue_yoy"] = growth("revenue_yoy", cur.get("revenue"), base.get("revenue"), period=label)
    out["net_income_yoy"] = growth("net_income_yoy", cur.get("net_income"), base.get("net_income"), period=label)
    m_now = safe_ratio("m", cur.get("operating_income"), cur.get("revenue"), scale=100)
    m_then = safe_ratio("m", base.get("operating_income"), base.get("revenue"), scale=100)
    if m_now.ok and m_then.ok:
        out["op_margin_change_bps"] = Metric(name="op_margin_change_bps", value=(m_now.value - m_then.value) * 100,
                                             unit="bps", period=label,
                                             inputs={"margin_now_pct": m_now.value, "margin_prior_pct": m_then.value})
    else:
        out["op_margin_change_bps"] = Metric.missing("op_margin_change_bps", "operating margin unavailable for one of the periods", period=label)
    return out


def _fy_label(ts: pd.Timestamp) -> str:
    # Indian fiscal years end 31 March: period ending 2026-03-31 is FY2026.
    return f"FY{ts.year}" if ts.month <= 3 else f"FY ending {ts.date()}"


NOT_MEANINGFUL_FOR_FINANCIALS = {"roce", "ev_ebitda", "interest_coverage", "debt_equity", "op_margin"}


def key_ratios(fin: pd.DataFrame, market_cap: float | None, is_financial: bool = False) -> dict[str, Metric]:
    a = wide(fin, "A")
    q = wide(fin, "Q")
    out: dict[str, Metric] = {}

    fy = a.iloc[-1] if not a.empty else pd.Series(dtype=float)
    fy_prev = a.iloc[-2] if len(a) >= 2 else pd.Series(dtype=float)
    fy_label = _fy_label(a.index[-1]) if not a.empty else None

    # Profitability and returns (annual, audited-period basis)
    out["net_margin"] = safe_ratio("net_margin", fy.get("net_income"), fy.get("revenue"), unit="pct", scale=100,
                                   den_label="revenue", period=fy_label)
    out["op_margin"] = safe_ratio("op_margin", fy.get("operating_income"), fy.get("revenue"), unit="pct", scale=100,
                                  den_label="revenue", period=fy_label)
    eq_now, eq_prev = _num(fy.get("total_equity")), _num(fy_prev.get("total_equity"))
    avg_eq = (eq_now + eq_prev) / 2 if eq_now is not None and eq_prev is not None else eq_now
    roe = safe_ratio("roe", fy.get("net_income"), avg_eq, unit="pct", scale=100, den_label="shareholders' equity", period=fy_label)
    if roe.ok and eq_prev is None:
        roe.reason = "closing equity used (opening equity unavailable)"
    out["roe"] = roe
    ta, cl = _num(fy.get("total_assets")), _num(fy.get("current_liabilities"))
    cap_employed = ta - cl if ta is not None and cl is not None else None
    ebit = fy.get("ebit") if _num(fy.get("ebit")) is not None else fy.get("operating_income")
    out["roce"] = safe_ratio("roce", ebit, cap_employed, unit="pct", scale=100, den_label="capital employed", period=fy_label)
    out["debt_equity"] = safe_ratio("debt_equity", fy.get("total_debt"), eq_now, unit="x", den_label="shareholders' equity", period=fy_label)
    out["interest_coverage"] = safe_ratio("interest_coverage", ebit, fy.get("interest_expense"), unit="x",
                                          den_label="interest expense", period=fy_label)
    if out["interest_coverage"].status == MetricStatus.UNDEFINED and _num(fy.get("interest_expense")) == 0:
        out["interest_coverage"].reason = "no interest expense reported"
    ocf, ni = _num(fy.get("operating_cash_flow")), _num(fy.get("net_income"))
    out["cash_conversion"] = safe_ratio("cash_conversion", ocf, ni, unit="x", den_label="net income", period=fy_label)
    fcf = _num(fy.get("free_cash_flow"))
    if fcf is None and ocf is not None and _num(fy.get("capex")) is not None:
        fcf = ocf + _num(fy.get("capex"))  # Yahoo reports capex as a negative number

    # Valuation: TTM where the quarterly series is complete, else latest FY (labelled)
    ni_ttm = ttm(q, "net_income")
    rev_ttm = ttm(q, "revenue")
    ebitda_ttm = ttm(q, "ebitda")
    def pick(ttm_m: Metric, fy_metric: str) -> tuple[float | None, str]:
        if ttm_m.ok:
            return ttm_m.value, ttm_m.period
        return _num(fy.get(fy_metric)), f"{fy_label} (TTM unavailable: {ttm_m.reason})"
    ni_v, ni_p = pick(ni_ttm, "net_income")
    rev_v, rev_p = pick(rev_ttm, "revenue")
    ebitda_v, ebitda_p = pick(ebitda_ttm, "ebitda")
    out["pe"] = safe_ratio("pe", market_cap, ni_v, unit="x", den_label="net income", period=ni_p)
    out["ps"] = safe_ratio("ps", market_cap, rev_v, unit="x", den_label="revenue", period=rev_p)
    # Balance sheet items from the latest available period (quarterly if newer, else annual)
    bs = _latest_balance(q, a)
    debt, cash, equity_latest = _num(bs.get("total_debt")), _num(bs.get("cash")), _num(bs.get("total_equity"))
    out["pb"] = safe_ratio("pb", market_cap, equity_latest, unit="x", den_label="book value")
    if market_cap is not None and debt is not None and cash is not None:
        ev = market_cap + debt - cash
        out["enterprise_value"] = Metric(name="enterprise_value", value=ev, unit="INR",
                                         inputs={"market_cap": market_cap, "total_debt": debt, "cash": cash})
        out["net_debt"] = Metric(name="net_debt", value=debt - cash, unit="INR")
        out["ev_ebitda"] = safe_ratio("ev_ebitda", ev, ebitda_v, unit="x", den_label="EBITDA", period=ebitda_p)
    else:
        for k in ("enterprise_value", "net_debt", "ev_ebitda"):
            out[k] = Metric.missing(k, "market cap, debt or cash unavailable")
    out["fcf_yield"] = safe_ratio("fcf_yield", fcf, market_cap, unit="pct", scale=100, den_label="market cap", period=fy_label)

    if is_financial:
        for k in NOT_MEANINGFUL_FOR_FINANCIALS:
            out[k] = Metric.missing(k, "not meaningful for banks/NBFCs/insurers (interest is operating cost; "
                                       "use NIM, GNPA, CASA, solvency - not yet ingested)", MetricStatus.UNDEFINED)
    return out


def _latest_balance(q: pd.DataFrame, a: pd.DataFrame) -> pd.Series:
    candidates = []
    for frame in (q, a):
        if not frame.empty and "total_equity" in frame.columns:
            s = frame["total_equity"].dropna()
            if not s.empty:
                candidates.append(frame.loc[s.index[-1]])
    if not candidates:
        return pd.Series(dtype=float)
    return max(candidates, key=lambda r: r.name)


def is_financial_industry(industry: str | None) -> bool:
    return bool(industry) and industry.strip().lower() in {"financial services", "banks", "insurance", "nbfc"}


def as_of_label(d: date | None) -> str:
    return d.isoformat() if d else "n/a"


SOURCE_PRECEDENCE = ("nse_xbrl", "yahoo")


def consistent_basis(fin: pd.DataFrame, source: str = "nse_xbrl") -> pd.DataFrame:
    """Keep only `source` rows on the same basis as its latest quarter, so growth never compares standalone with
    consolidated quarters (other sources then fill the dropped periods)."""
    if fin.empty or "basis" not in fin.columns or "source" not in fin.columns:
        return fin
    rows = fin[(fin["source"] == source) & (fin["period_type"] == "Q")]
    if rows.empty:
        return fin
    latest = rows.sort_values("period_end")["basis"].iloc[-1]
    return fin[~((fin["source"] == source) & (fin["basis"] != latest))]


def prefer_sources(fin: pd.DataFrame, order: tuple[str, ...] = SOURCE_PRECEDENCE) -> pd.DataFrame:
    """One row per (period_end, period_type, metric): the highest-precedence source wins. Exchange filings
    (official, point-in-time) outrank the aggregator; other sources fill periods/metrics the filings lack."""
    if fin.empty or "source" not in fin.columns:
        return fin
    rank = {s: i for i, s in enumerate(order)}
    f = fin.assign(_r=fin["source"].map(lambda s: rank.get(s, len(rank))))
    return f.sort_values("_r").drop_duplicates(["period_end", "period_type", "metric"], keep="first").drop(columns="_r")


def reconcile_sources(fin: pd.DataFrame, a: str = "nse_xbrl", b: str = "yahoo",
                      metrics: tuple[str, ...] = ("revenue", "net_income"), tolerance: float = 0.02) -> dict:
    """Compare overlapping quarterly values between two sources. Differences are reported, never averaged away."""
    if fin.empty or "source" not in fin.columns:
        return {"compared": 0, "conflicts": []}
    q = fin[(fin["period_type"] == "Q") & fin["metric"].isin(metrics)]
    x = q[q["source"] == a].set_index(["period_end", "metric"])["value"]
    y = q[q["source"] == b].set_index(["period_end", "metric"])["value"]
    both = x.index.intersection(y.index)
    conflicts = []
    for k in both:
        va, vb = float(x[k]), float(y[k])
        if vb != 0 and abs(va / vb - 1) > tolerance:
            conflicts.append({"period_end": str(k[0]), "metric": k[1], a: va, b: vb, "diff_pct": round((va / vb - 1) * 100, 2)})
    return {"compared": int(len(both)), "conflicts": conflicts}
