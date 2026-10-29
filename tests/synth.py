"""Synthetic, fully deterministic market data for tests. Clearly not real data: used to pin rule behaviour."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd


def bars_from_closes(closes, volume=1_000_000.0, spread=0.01, start="2024-01-01", volumes=None) -> pd.DataFrame:
    closes = np.asarray(closes, dtype=float)
    dates = pd.bdate_range(start, periods=len(closes))
    opens = np.r_[closes[0], closes[:-1]]
    highs = np.maximum(opens, closes) * (1 + spread / 2)
    lows = np.minimum(opens, closes) * (1 - spread / 2)
    vols = np.full(len(closes), volume) if volumes is None else np.asarray(volumes, dtype=float)
    return pd.DataFrame({"date": [d.date() for d in dates], "open": opens, "high": highs, "low": lows,
                         "close": closes, "adj_close": closes, "volume": vols})


def uptrend_breakout() -> pd.DataFrame:
    """Uptrend, a 20-bar V-shaped base (~11% deep), then a 3x-volume close just above the base.
    Expected: qualifying breakout, target = measured move."""
    up = np.linspace(100, 150, 230)
    base = np.r_[np.linspace(150, 133, 10), np.linspace(133, 149.5, 10)]
    closes = np.r_[up, base, 151.5]
    vols = np.r_[np.full(len(closes) - 1, 1e6), 3e6]
    return bars_from_closes(closes, volumes=vols, spread=0.004)


def choppy_breakout() -> pd.DataFrame:
    """Breakout from a shallow, choppy base: valid setup but the measured move is small relative to ATR.
    Expected: below_threshold on reward/risk."""
    up = np.linspace(100, 150, 230)
    base = 146 + 4 * np.sin(np.linspace(0, 6 * np.pi, 25))
    closes = np.r_[up, base, 151.8]
    vols = np.r_[np.full(len(closes) - 1, 1e6), 3e6]
    return bars_from_closes(closes, volumes=vols, spread=0.004)


def uptrend_pullback(top: float = 177.0) -> pd.DataFrame:
    """Uptrend to a swing high, a zig-zag pullback towards the 20/50-day averages, then a bounce bar.
    Expected (top=177): qualifying pullback, target = prior swing high."""
    up = np.linspace(100, top, 225)
    pull = [174.0, 172.2, 172.9, 170.8, 169.9, 170.6, 168.6]
    return bars_from_closes(np.r_[up, pull, 169.6], spread=0.006)


def downtrend() -> pd.DataFrame:
    return bars_from_closes(np.linspace(200, 120, 260))


def short_history() -> pd.DataFrame:
    return bars_from_closes(np.linspace(100, 110, 120))


def benchmark(n: int, drift_to: float = 1.1) -> pd.Series:
    b = bars_from_closes(np.linspace(100, 100 * drift_to, n))
    return pd.Series(b["close"].values, index=pd.to_datetime(b["date"]))


def financials(rows: list[tuple]) -> pd.DataFrame:
    """rows: (period_end 'YYYY-MM-DD', period_type, metric, value)."""
    df = pd.DataFrame(rows, columns=["period_end", "period_type", "metric", "value"])
    df["period_end"] = [date.fromisoformat(x) for x in df["period_end"]]
    df["statement"], df["currency"], df["basis"], df["source_field"] = "income", "INR", "unknown", None
    df["available_at"], df["available_at_method"] = pd.NaT, None
    return df


def quarterly_series(metric: str, values: dict[str, float]) -> list[tuple]:
    return [(pe, "Q", metric, v) for pe, v in values.items()]


QUARTERS = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]


def healthy_company(rev_growth_q: float = 0.05, margin: float = 0.2, ocf_ratio: float = 1.1,
                    net_income_sign: float = 1.0) -> pd.DataFrame:
    rows: list[tuple] = []
    rev = 1000.0
    for q in QUARTERS:
        rows += [(q, "Q", "revenue", rev), (q, "Q", "operating_income", rev * margin),
                 (q, "Q", "net_income", net_income_sign * rev * margin * 0.7), (q, "Q", "ebitda", rev * margin * 1.2)]
        rev *= 1 + rev_growth_q
    for fy, scale in (("2025-03-31", 1.0), ("2026-03-31", 1.25)):
        r = 4000 * scale
        ni = net_income_sign * r * margin * 0.7
        rows += [(fy, "A", "revenue", r), (fy, "A", "operating_income", r * margin), (fy, "A", "net_income", ni),
                 (fy, "A", "ebit", r * margin), (fy, "A", "ebitda", r * margin * 1.2), (fy, "A", "interest_expense", 20),
                 (fy, "A", "total_equity", 3000 * scale), (fy, "A", "total_assets", 6000 * scale),
                 (fy, "A", "current_liabilities", 1000 * scale), (fy, "A", "total_debt", 600 * scale),
                 (fy, "A", "cash", 300 * scale), (fy, "A", "operating_cash_flow", abs(ni) * ocf_ratio),
                 (fy, "A", "capex", -200 * scale)]
    return financials(rows)
