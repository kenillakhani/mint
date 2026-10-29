"""NSE official sources.

  * Index constituent CSVs and daily UDiFF bhavcopy from nsearchives.nseindia.com (static archive files).
  * Corporate announcements from the www.nseindia.com JSON API (undocumented; may start requiring cookies).

Terms: NSE owns this data. Personal, local, non-redistributed use only; see docs/data-sources.md.
Access is rate-limited (>= 2 s between requests) and immutable files are cached under data/raw/nse.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pandas as pd

from mint.core.models import DataOrigin, Instrument, Provenance
from mint.data import normalize
from mint.data.http import PoliteClient, raw_cache_dir

ARCHIVES = "https://nsearchives.nseindia.com"
INDEX_FILES = {
    "NIFTY 50": "ind_nifty50list.csv",
    "NIFTY NEXT 50": "ind_niftynext50list.csv",
    "NIFTY 100": "ind_nifty100list.csv",
    "NIFTY 500": "ind_nifty500list.csv",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def instrument_from_row(symbol: str, name: str, industry: str | None, isin: str | None) -> Instrument:
    return Instrument(instrument_id=f"NSE:{symbol}", exchange="NSE", symbol=symbol, name=name, isin=isin,
                      industry=industry, provider_symbols={"yahoo": f"{symbol}.NS", "nse": symbol})


class NseProvider:
    name = "nse"

    def __init__(self, client: PoliteClient | None = None):
        self.client = client or PoliteClient(min_interval=2.0, cache_dir=raw_cache_dir("nse"))

    def index_constituents(self, index_name: str) -> tuple[list[Instrument], Provenance]:
        fname = INDEX_FILES.get(index_name.upper())
        if fname is None:
            raise ValueError(f"unknown index {index_name!r}; known: {sorted(INDEX_FILES)}")
        url = f"{ARCHIVES}/content/indices/{fname}"
        df = normalize.nse_index_csv(self.client.get(url))
        instruments = [instrument_from_row(r.symbol, r.name, r.industry, r.isin) for r in df.itertuples()]
        return instruments, Provenance(source="nse_archives", source_ref=url, retrieved_at=_now())

    def eod(self, session: date) -> tuple[pd.DataFrame, Provenance]:
        url = f"{ARCHIVES}/content/cm/BhavCopy_NSE_CM_0_0_0_{session:%Y%m%d}_F_0000.csv.zip"
        content = self.client.get(url, cache=True)  # immutable once published
        return normalize.nse_bhavcopy(content), Provenance(source="nse_bhavcopy", source_ref=url, retrieved_at=_now())

    def announcements(self, symbol: str, start: date, end: date) -> tuple[pd.DataFrame, Provenance]:
        url = "https://www.nseindia.com/api/corporate-announcements"
        params = {"index": "equities", "symbol": symbol, "from_date": f"{start:%d-%m-%Y}", "to_date": f"{end:%d-%m-%Y}"}
        content = self.client.get(url, params=params, headers={"Accept": "application/json",
                                                               "Referer": "https://www.nseindia.com/"})
        items = json.loads(content)
        if not isinstance(items, list):
            raise ValueError(f"unexpected announcements payload type {type(items).__name__}")
        return normalize.nse_announcements(items), Provenance(source="nse_announcements",
                                                              source_ref=f"{url}?symbol={symbol}", retrieved_at=_now())


class FixtureUniverse:
    """Offline universe from a saved NSE index CSV. Marked origin=fixture everywhere it flows."""

    name = "fixture"

    def __init__(self, path):
        self.path = path

    def index_constituents(self, index_name: str) -> tuple[list[Instrument], Provenance]:
        df = normalize.nse_index_csv(open(self.path, "rb").read())
        return ([instrument_from_row(r.symbol, r.name, r.industry, r.isin) for r in df.itertuples()],
                Provenance(source="nse_archives", source_ref=str(self.path), retrieved_at=_now(),
                           origin=DataOrigin.FIXTURE, notes="saved copy of the NSE constituents file"))
