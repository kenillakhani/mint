"""NSE official sources.

  * Index constituent CSVs and daily UDiFF bhavcopy from nsearchives.nseindia.com (static archive files).
  * Corporate announcements from the www.nseindia.com JSON API (undocumented; may start requiring cookies).
  * Securities master (EQUITY_L.csv: every listed equity) from nsearchives.
  * Live market data (LiveHub): market-wide latest announcements, index constituent quotes (marketWatchApi
    getIndicesData, the endpoint the Next.js site uses since the old /api/equity-stockIndices began returning 404),
    /api/allIndices and /api/marketStatus. All verified 2026-11-01 to work without cookies; if NSE starts answering
    401/403, the provider primes a cookie session from a public page and retries once.

Terms: NSE owns this data. Personal, local, non-redistributed use only; see docs/data-sources.md.
Access is rate-limited (>= 2 s between requests) and immutable files are cached under data/raw/nse.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime, timezone

import pandas as pd

from mint.core.models import DataOrigin, Instrument, Provenance
from mint.data import normalize, xbrl_results
from mint.data.http import FetchError, PoliteClient, raw_cache_dir

ARCHIVES = "https://nsearchives.nseindia.com"
WWW = "https://www.nseindia.com"
EQUITY_MASTER_URL = f"{ARCHIVES}/content/equities/EQUITY_L.csv"
LIVE_REFERER = f"{WWW}/market-data/live-equity-market"
COOKIE_PRIME_URL = LIVE_REFERER   # the homepage answers 403 to non-browser clients; this page sets the cookies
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

    def __init__(self, client: PoliteClient | None = None, archive_client: PoliteClient | None = None):
        from mint.config import load_config
        ing = load_config().get("ingest", {})
        self.client = client or PoliteClient(min_interval=ing.get("nse_api_interval_seconds", 2.0),
                                             cache_dir=raw_cache_dir("nse"))
        # static archive files (XBRL): immutable, cached gzip-compressed; rate from config
        self.archive = archive_client or PoliteClient(min_interval=ing.get("nse_archive_interval_seconds", 1.0),
                                                      cache_dir=raw_cache_dir("nse"), circuit_breaker=True)

    def _api(self, path: str, params: dict):
        content = self.client.get(f"https://www.nseindia.com/api/{path}", params=params,
                                  headers={"Accept": "application/json", "Referer": "https://www.nseindia.com/"})
        return json.loads(content)

    # ------------------------------------------------------------ live endpoints (LiveHub)
    _primed_at: float = 0.0
    _prime_lock = threading.Lock()

    def _prime_session(self) -> None:
        """GET a public page so Akamai sets its cookies on the shared httpx client (cookie jar persists)."""
        with self._prime_lock:
            if time.monotonic() - self._primed_at < 60:
                return
            self.client.get(COOKIE_PRIME_URL, headers={"Accept": "text/html,application/xhtml+xml"})
            self._primed_at = time.monotonic()

    def _live_json(self, path: str, params: dict | None = None, referer: str = f"{WWW}/"):
        url = f"{WWW}/api/{path}"
        headers = {"Accept": "application/json", "Referer": referer}
        try:
            content = self.client.get(url, params=params, headers=headers)
        except FetchError as e:
            if e.status not in (401, 403):
                raise
            self._prime_session()
            content = self.client.get(url, params=params, headers=headers)
        return json.loads(content)

    def equity_master(self) -> tuple[pd.DataFrame, Provenance]:
        """Every NSE-listed equity (all series in EQUITY_L.csv: EQ, BE, BZ). Re-fetched each run (it changes daily)."""
        df = normalize.nse_equity_list(self.client.get(EQUITY_MASTER_URL))
        return df, Provenance(source="nse_equity_master", source_ref=EQUITY_MASTER_URL, retrieved_at=_now())

    def latest_announcements(self, start: date | None = None, end: date | None = None) -> tuple[pd.DataFrame, Provenance]:
        """Market-wide corporate announcements. Without dates NSE returns the latest 20; with from/to dates it returns
        the whole window (about 300 per weekday), used to backfill after a gap."""
        params = {"index": "equities"}
        if start and end:
            params |= {"from_date": f"{start:%d-%m-%Y}", "to_date": f"{end:%d-%m-%Y}"}
        items = self._live_json("corporate-announcements", params)
        if not isinstance(items, list):
            raise ValueError(f"unexpected announcements payload type {type(items).__name__}")
        ref = f"{WWW}/api/corporate-announcements?" + "&".join(f"{k}={v}" for k, v in params.items())
        return normalize.nse_announcements(items), Provenance(source="nse_announcements", source_ref=ref,
                                                              retrieved_at=_now())

    def live_index(self, index_name: str = "NIFTY TOTAL MKT") -> tuple[list[dict], dict, Provenance]:
        """Constituent quotes of one index (NSE's short index name, e.g. 'NIFTY TOTAL MKT' = 750 stocks, the broadest
        broad-market index; 'NIFTY 500'; 'NIFTY SME EMERGE'). Returns (quotes, meta, provenance)."""
        payload = self._live_json("NextApi/apiClient/marketWatchApi",
                                  {"functionName": "getIndicesData", "symbol": index_name}, referer=LIVE_REFERER)
        quotes, meta = normalize.nse_index_quotes(payload)
        if not quotes:
            raise ValueError(f"no constituents returned for index {index_name!r} (unknown short name?)")
        return quotes, meta, Provenance(source="nse_live_index", source_ref=f"getIndicesData {index_name}",
                                        retrieved_at=_now())

    def all_indices(self) -> tuple[list[dict], Provenance]:
        rows = normalize.nse_all_indices(self._live_json("allIndices"))
        return rows, Provenance(source="nse_all_indices", source_ref=f"{WWW}/api/allIndices", retrieved_at=_now())

    def market_status(self) -> tuple[list[dict], Provenance]:
        rows = normalize.nse_market_status(self._live_json("marketStatus"))
        return rows, Provenance(source="nse_market_status", source_ref=f"{WWW}/api/marketStatus", retrieved_at=_now())

    def results_filings(self, symbol: str) -> tuple[list[dict], Provenance]:
        """Quarterly results filings from both eras: corporates-financial-results (to Dec-2024) and integrated
        filings (2025+). Each row carries the exchange dissemination time and the XBRL URL."""
        rows = xbrl_results.nse_results_list(self._api("corporates-financial-results",
                                                       {"index": "equities", "period": "Quarterly", "symbol": symbol}))
        rows += xbrl_results.nse_integrated_list(self._api("integrated-filing-results",
                                                           {"index": "equities", "symbol": symbol,
                                                            "type": "Integrated Filing- Financials"}))
        return rows, Provenance(source="nse_results", source_ref=f"results filings {symbol}", retrieved_at=_now())

    def xbrl(self, url: str) -> bytes:
        if not url.startswith(ARCHIVES + "/"):
            raise ValueError(f"refusing non-NSE-archive XBRL url {url!r}")
        return self.archive.get(url, cache=True, compress=True)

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
