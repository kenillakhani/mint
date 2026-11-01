"""Provider interfaces. The rest of the system depends on these, never on a vendor module directly.

DataFrame contracts (column names are part of the interface; adapters normalise to them):
  bars:          date, open, high, low, close, adj_close, volume
  actions:       ex_date, action_type ('split'|'dividend'), value
  financials:    see data.normalize.FINANCIAL_COLUMNS
  earnings:      event_time, eps_estimate, eps_reported, surprise_pct
  announcements: see data.normalize.ANNOUNCEMENT_COLUMNS
  bhavcopy:      date, symbol, isin, series, open, high, low, close, prev_close, volume, traded_value
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol, runtime_checkable

import pandas as pd

from mint.core.models import Instrument, Provenance


@dataclass
class PriceHistory:
    bars: pd.DataFrame
    actions: pd.DataFrame
    adjustment: str          # e.g. 'split_adjusted' | 'unadjusted'
    provenance: Provenance


@dataclass
class FundamentalsBundle:
    financials: pd.DataFrame
    earnings: pd.DataFrame
    snapshot: dict            # last_price, shares_outstanding, market_cap, currency
    provenance: Provenance
    warnings: list[str] = field(default_factory=list)


@runtime_checkable
class UniverseProvider(Protocol):
    name: str
    def index_constituents(self, index_name: str) -> tuple[list[Instrument], Provenance]: ...


@runtime_checkable
class PriceProvider(Protocol):
    name: str
    def daily_history(self, instrument: Instrument, period: str) -> PriceHistory: ...


@runtime_checkable
class FundamentalsProvider(Protocol):
    name: str
    def fundamentals(self, instrument: Instrument) -> FundamentalsBundle: ...


@runtime_checkable
class EodSnapshotProvider(Protocol):
    """Whole-market end-of-day file for one session (e.g. exchange bhavcopy)."""
    name: str
    def eod(self, session: date) -> tuple[pd.DataFrame, Provenance]: ...


@runtime_checkable
class AnnouncementProvider(Protocol):
    name: str
    def announcements(self, symbol: str, start: date, end: date) -> tuple[pd.DataFrame, Provenance]: ...


@runtime_checkable
class LiveMarketProvider(Protocol):
    """Intraday market snapshots and the market-wide filings stream (LiveHub pollers)."""
    name: str
    def latest_announcements(self, start: date | None = None, end: date | None = None) -> tuple[pd.DataFrame, Provenance]: ...
    def live_index(self, index_name: str) -> tuple[list[dict], dict, Provenance]: ...
    def all_indices(self) -> tuple[list[dict], Provenance]: ...


@runtime_checkable
class HeadlineProvider(Protocol):
    """News headlines (title, summary, link, time; never article bodies). Returns (NewsItem dicts, per-feed status)."""
    name: str
    def fetch_all(self, due_only: bool = False) -> tuple[list[dict], dict[str, dict]]: ...
