"""Domain contracts shared across modules.

Rule of thumb: anything that crosses a module boundary is one of these types (or a DataFrame whose
columns are documented in storage/schema.sql). Analytics never return a bare float when the value can
be invalid: they return a Metric that carries the reason it is missing.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class DataOrigin(StrEnum):
    LIVE = "live"          # fetched from a real provider during an ingest run
    FIXTURE = "fixture"    # bundled sample data for tests/offline demos; never presented as live


class Provenance(BaseModel):
    source: str                         # provider id, e.g. "yahoo", "nse_archives"
    source_ref: str | None = None       # URL, symbol, or file the value came from
    retrieved_at: datetime
    origin: DataOrigin = DataOrigin.LIVE
    notes: str | None = None


class Instrument(BaseModel):
    """Exchange-listed security. `instrument_id` is our stable key: '<EXCHANGE>:<SYMBOL>'."""

    instrument_id: str
    exchange: str
    symbol: str
    name: str
    isin: str | None = None
    industry: str | None = None
    asset_class: str = "equity"
    currency: str = "INR"
    provider_symbols: dict[str, str] = Field(default_factory=dict)  # e.g. {"yahoo": "RELIANCE.NS"}


class MetricStatus(StrEnum):
    OK = "ok"
    UNAVAILABLE = "unavailable"   # input data missing
    UNDEFINED = "undefined"       # mathematically or economically meaningless (e.g. P/E on losses)


class Metric(BaseModel):
    name: str
    value: float | None = None
    status: MetricStatus = MetricStatus.OK
    reason: str | None = None
    unit: str | None = None       # "ratio", "pct", "INR", "x"
    inputs: dict[str, Any] = Field(default_factory=dict)
    period: str | None = None     # e.g. "TTM to 2026-06-30", "FY2026"

    @property
    def ok(self) -> bool:
        return self.status == MetricStatus.OK and self.value is not None

    @classmethod
    def missing(cls, name: str, reason: str, status: MetricStatus = MetricStatus.UNAVAILABLE, **kw) -> "Metric":
        return cls(name=name, value=None, status=status, reason=reason, **kw)


class SetupStatus(StrEnum):
    QUALIFYING = "qualifying"           # setup found and passes all risk filters
    BELOW_THRESHOLD = "below_threshold" # setup found but fails a filter (R:R, liquidity, ...)
    NO_SETUP = "no_setup"               # no rule-defined setup on the latest bar
    INCOMPLETE = "incomplete"           # insufficient data to define levels


class TargetLevel(BaseModel):
    price: float
    method: str          # "prior_swing_high", "measured_move", "atr_projection"
    structural: bool     # False for projections with no chart structure behind them


class TradePlan(BaseModel):
    """Long-only swing plan. All prices in the instrument currency, per share."""

    setup: str
    status: SetupStatus
    as_of: date
    reference_price: float | None = None
    entry: float | None = None
    stop: float | None = None
    targets: list[TargetLevel] = Field(default_factory=list)
    reward_risk_gross: float | None = None
    reward_risk_net: float | None = None   # after estimated costs and slippage
    risk_per_share: float | None = None
    reward_per_share: float | None = None
    upside_pct: float | None = None
    downside_pct: float | None = None
    horizon: str | None = None
    rationale: list[str] = Field(default_factory=list)
    failure_modes: list[str] = Field(default_factory=list)
    filter_failures: list[str] = Field(default_factory=list)
    inputs: dict[str, Any] = Field(default_factory=dict)


class ScoreComponent(BaseModel):
    name: str
    score: float | None          # 0-100, None when unavailable
    weight: float
    explanation: str
    evidence: dict[str, Any] = Field(default_factory=dict)


class CompositeScore(BaseModel):
    total: float | None
    coverage: float              # share of configured weight with available data, 0-1
    components: list[ScoreComponent]
