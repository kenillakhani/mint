"""Yahoo Finance via yfinance: split-adjusted daily history, statements, earnings dates, market cap.

Status: SECONDARY source. Unofficial API, personal non-commercial use per Yahoo terms, no SLA, intermittent
HTTP 429s, and quarterly statements have gaps. Statement basis (consolidated/standalone) is not stated
by the provider and is recorded as 'unknown'. It has no filing timestamps; availability is approximated
from earnings dates (data/normalize.attach_availability).
"""

from __future__ import annotations

import time
import warnings
from datetime import datetime, timezone

import pandas as pd

from mint.core.models import Instrument, Provenance
from mint.data import normalize
from mint.data.providers.base import FundamentalsBundle, PriceHistory

warnings.filterwarnings("ignore", message=".*inplace keyword.*")


def _yf():
    import yfinance  # imported lazily so tests and offline commands do not need network setup
    return yfinance


class YahooProvider:
    name = "yahoo"

    def __init__(self, pause: float = 0.4):
        self.pause = pause

    def _ticker(self, instrument: Instrument):
        sym = instrument.provider_symbols.get("yahoo")
        if not sym:
            raise ValueError(f"no yahoo symbol for {instrument.instrument_id}")
        time.sleep(self.pause)
        return _yf().Ticker(sym), sym

    def benchmark_history(self, symbol: str, period: str) -> PriceHistory:
        t = _yf().Ticker(symbol)
        bars, actions = normalize.yahoo_bars(t.history(period=period, interval="1d", auto_adjust=False, actions=True))
        return PriceHistory(bars, actions, "index_level",
                            Provenance(source="yahoo", source_ref=symbol, retrieved_at=datetime.now(timezone.utc)))

    def daily_history(self, instrument: Instrument, period: str) -> PriceHistory:
        t, sym = self._ticker(instrument)
        hist = t.history(period=period, interval="1d", auto_adjust=False, actions=True, raise_errors=True)
        bars, actions = normalize.yahoo_bars(hist)
        return PriceHistory(bars, actions, "split_adjusted",
                            Provenance(source="yahoo", source_ref=sym, retrieved_at=datetime.now(timezone.utc),
                                       notes="close is split-adjusted; adj_close is split+dividend adjusted"))

    def earnings_history(self, instrument: Instrument, limit: int = 60) -> tuple[pd.DataFrame, Provenance]:
        """Earnings dates with consensus EPS estimate, reported EPS and surprise (about 15-20 years for large caps).
        The estimate is Yahoo's final pre-announcement consensus; revisions history is not available."""
        t, sym = self._ticker(instrument)
        return (normalize.yahoo_earnings(t.get_earnings_dates(limit=limit)),
                Provenance(source="yahoo", source_ref=f"{sym} earnings_dates", retrieved_at=datetime.now(timezone.utc)))

    def fundamentals(self, instrument: Instrument) -> FundamentalsBundle:
        t, sym = self._ticker(instrument)
        warn: list[str] = []
        parts = []
        for attr, stmt, ptype in [("quarterly_income_stmt", "income", "Q"), ("income_stmt", "income", "A"),
                                  ("quarterly_balance_sheet", "balance", "Q"), ("balance_sheet", "balance", "A"),
                                  ("quarterly_cashflow", "cashflow", "Q"), ("cashflow", "cashflow", "A")]:
            try:
                parts.append(normalize.statement_to_long(getattr(t, attr), stmt, ptype))
            except Exception as e:  # provider returns partial data routinely; record and continue
                warn.append(f"{attr}: {type(e).__name__}: {e}")
        fin = pd.concat([p for p in parts if not p.empty], ignore_index=True) if any(not p.empty for p in parts) \
            else pd.DataFrame(columns=normalize.FINANCIAL_COLUMNS)
        try:
            earnings = normalize.yahoo_earnings(t.get_earnings_dates(limit=60))
        except Exception as e:
            earnings = normalize.yahoo_earnings(None)
            warn.append(f"earnings_dates: {type(e).__name__}: {e}")
        fin = normalize.attach_availability(fin, earnings)
        snapshot = {}
        try:
            fi = t.fast_info
            snapshot = {"last_price": fi["lastPrice"], "shares_outstanding": fi["shares"],
                        "market_cap": fi["marketCap"], "currency": fi["currency"]}
        except Exception as e:
            warn.append(f"fast_info: {type(e).__name__}: {e}")
        return FundamentalsBundle(fin, earnings, snapshot,
                                  Provenance(source="yahoo", source_ref=sym, retrieved_at=datetime.now(timezone.utc)),
                                  warn)
