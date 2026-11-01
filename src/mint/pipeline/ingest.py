"""Ingest job: universe -> prices -> fundamentals -> announcements -> exchange EOD cross-check.

Each provider failure is recorded (data_issues, ingest_runs) and the job continues in degraded mode.
DB writes happen in short per-instrument transactions so the web UI can read between them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from mint.config import PROJECT_ROOT, load_config
from mint.core.models import Instrument
from mint.data import quality
from mint.data.http import FetchError
from mint.data.providers.nse import FixtureUniverse, NseProvider
from mint.data.providers.yahoo import YahooProvider
from mint.graph import store as graph
from mint.storage import repo
from mint.storage.db import connect

BENCHMARK_ID = "IDX:NIFTY50"
FIXTURE_UNIVERSE = PROJECT_ROOT / "tests" / "fixtures" / "ind_nifty50list.csv"


@dataclass
class IngestReport:
    run_id: str
    universe_source: str = ""
    instruments: int = 0
    prices_ok: int = 0
    fundamentals_ok: int = 0
    announcements: int = 0
    bhav_sessions: list[str] = field(default_factory=list)
    reconciled: int = 0
    failures: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if not self.instruments or (self.prices_ok == 0):
            return "failed"
        return "partial" if self.failures else "ok"


def _log(echo: Callable[[str], None] | None, msg: str) -> None:
    if echo:
        echo(msg)


def load_universe(index_name: str, nse: NseProvider, offline: bool = False) -> tuple[list[Instrument], object, list[str]]:
    warnings = []
    if not offline:
        try:
            inst, prov = nse.index_constituents(index_name)
            return inst, prov, warnings
        except (FetchError, ValueError) as e:
            warnings.append(f"NSE constituents unavailable ({e}); using saved fixture file")
    inst, prov = FixtureUniverse(FIXTURE_UNIVERSE).index_constituents(index_name)
    return inst, prov, warnings


def run_ingest(index_name: str | None = None, limit: int | None = None, symbols: list[str] | None = None,
               fundamentals: bool = True, announcements_days: int = 120, bhav_sessions: int = 5,
               echo: Callable[[str], None] | None = print, period: str | None = None) -> IngestReport:
    cfg = load_config()
    index_name = index_name or cfg["universe"]["index"]
    run_id = f"ingest-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    rep = IngestReport(run_id=run_id)
    nse, yahoo = NseProvider(), YahooProvider(pause=cfg["ingest"]["request_pause_seconds"])
    period = period or cfg["ingest"]["price_history_period"]

    with connect() as con:
        repo.start_run(con, run_id, "ingest", "nse+yahoo")

    # 1. Universe (official NSE file; fixture fallback is labelled as such)
    instruments, prov, warns = load_universe(index_name, nse)
    rep.failures += warns
    if symbols:
        instruments = [i for i in instruments if i.symbol in set(symbols)]
    if limit:
        instruments = instruments[:limit]
    rep.instruments, rep.universe_source = len(instruments), f"{prov.source} ({prov.origin.value})"
    with connect() as con:
        repo.upsert_instruments(con, instruments, prov, index_name=index_name)
        graph.seed_from_instruments(con, instruments, prov)
        if warns:
            repo.record_issues(con, run_id, None, [{"severity": "warning", "check_name": "universe_fallback", "detail": w}
                                                   for w in warns])
    _log(echo, f"universe: {len(instruments)} instruments from {rep.universe_source}")

    # 2. Benchmark
    try:
        bh = yahoo.benchmark_history(cfg["universe"]["benchmark_symbol"], period)
        with connect() as con:
            repo.upsert_bars(con, BENCHMARK_ID, bh.bars, bh.adjustment, bh.provenance)
        _log(echo, f"benchmark {cfg['universe']['benchmark_symbol']}: {len(bh.bars)} bars")
    except Exception as e:
        rep.failures.append(f"benchmark: {type(e).__name__}: {e}")

    # 3. Per-instrument prices, fundamentals, announcements
    today = date.today()
    for n, inst in enumerate(instruments, 1):
        iid = inst.instrument_id
        try:
            ph = yahoo.daily_history(inst, period)
            ph.bars, cleaned = quality.drop_placeholder_bars(ph.bars)
            issues = cleaned + quality.check_bars(ph.bars, ph.actions, today=today)
            with connect() as con:
                repo.upsert_bars(con, iid, ph.bars, ph.adjustment, ph.provenance)
                repo.upsert_actions(con, iid, ph.actions, ph.provenance)
                repo.record_issues(con, run_id, iid, issues)
            rep.prices_ok += 1
        except Exception as e:
            rep.failures.append(f"{inst.symbol} prices: {type(e).__name__}: {str(e)[:160]}")
            with connect() as con:
                repo.record_issues(con, run_id, iid, [{"severity": "error", "check_name": "price_fetch_failed",
                                                       "detail": f"{type(e).__name__}: {str(e)[:300]}"}])
        if fundamentals:
            try:
                fb = yahoo.fundamentals(inst)
                with connect() as con:
                    repo.upsert_financials(con, iid, fb.financials, fb.provenance)
                    repo.upsert_earnings(con, iid, fb.earnings, fb.provenance)
                    repo.insert_snapshot(con, iid, fb.snapshot, fb.provenance)
                    if fb.warnings:
                        repo.record_issues(con, run_id, iid, [{"severity": "info", "check_name": "fundamentals_partial",
                                                               "detail": w[:300]} for w in fb.warnings])
                rep.fundamentals_ok += 1
            except Exception as e:
                rep.failures.append(f"{inst.symbol} fundamentals: {type(e).__name__}: {str(e)[:160]}")
        if announcements_days:
            try:
                ann, aprov = nse.announcements(inst.symbol, today - timedelta(days=announcements_days), today)
                with connect() as con:
                    rep.announcements += repo.upsert_announcements(con, iid, ann, aprov)
            except Exception as e:
                rep.failures.append(f"{inst.symbol} announcements: {type(e).__name__}: {str(e)[:160]}")
        _log(echo, f"[{n}/{len(instruments)}] {inst.symbol}")

    # 4. Official exchange EOD for recent sessions: stored unadjusted and reconciled against the primary series
    if bhav_sessions:
        _bhavcopy_crosscheck(nse, instruments, run_id, rep, bhav_sessions, echo)

    with connect() as con:
        repo.finish_run(con, run_id, rep.status, rep.prices_ok, len(rep.failures), "\n".join(rep.failures[:50]))
    return rep


def _bhavcopy_crosscheck(nse: NseProvider, instruments: list[Instrument], run_id: str, rep: IngestReport,
                         sessions: int, echo) -> None:
    by_symbol = {i.symbol: i.instrument_id for i in instruments}
    frames, d, tries = [], date.today(), 0
    while len(frames) < sessions and tries < sessions * 3:
        tries += 1
        if d.weekday() < 5:
            try:
                eod, prov = nse.eod(d)
                frames.append((eod[eod["symbol"].isin(by_symbol)], prov))
                rep.bhav_sessions.append(d.isoformat())
            except FetchError as e:
                if e.status != 404:  # 404 = holiday or not yet published
                    rep.failures.append(f"bhavcopy {d}: {e}")
        d -= timedelta(days=1)
    if not frames:
        return
    with connect() as con:
        for eod, prov in frames:
            for sym, grp in eod.groupby("symbol"):
                repo.upsert_bars(con, by_symbol[sym], grp[["date", "open", "high", "low", "close", "volume"]],
                                 "unadjusted", prov, replace_history=False)
        for sym, iid in by_symbol.items():
            primary, ref = repo.bars(con, iid, "yahoo"), repo.bars(con, iid, "nse_bhavcopy")
            if primary.empty or ref.empty:
                continue
            issues, n = quality.reconcile_closes(primary, ref)
            rep.reconciled += 1 if n else 0
            repo.record_issues(con, run_id, iid, issues)
    _log(echo, f"bhavcopy cross-check: sessions {rep.bhav_sessions}, {rep.reconciled} instruments compared")


def run_earnings_ingest(index_name: str | None = None, limit: int = 60,
                        echo: Callable[[str], None] | None = print) -> tuple[int, list[str]]:
    """Light job: earnings dates + EPS consensus/actuals only (feeds event studies such as post-earnings drift)."""
    cfg = load_config()
    index_name = index_name or cfg["universe"]["index"]
    yahoo = YahooProvider(pause=cfg["ingest"]["request_pause_seconds"])
    with connect(read_only=True) as con:
        insts = repo.instruments(con, index_name)
    rows, failures = 0, []
    for n, inst in enumerate(insts, 1):
        try:
            e, prov = yahoo.earnings_history(inst, limit)
            with connect() as con:
                rows += repo.upsert_earnings(con, inst.instrument_id, e, prov)
        except Exception as ex:
            failures.append(f"{inst.symbol}: {type(ex).__name__}: {str(ex)[:120]}")
        _log(echo, f"[{n}/{len(insts)}] {inst.symbol}")
    return rows, failures


# canonical names used by analytics/fundamentals.py for income-statement lines from exchange filings
FILED_TO_CANONICAL = {"revenue": "revenue", "operating_income": "operating_income", "ebitda": "ebitda", "ebit": "ebit",
                      "pretax_income": "pretax_income", "net_income": "net_income", "eps_diluted": "eps_diluted",
                      "eps_basic": "eps_basic", "finance_costs": "interest_expense", "exceptional_items": "unusual_items",
                      "shares_outstanding": "shares_outstanding"}


def run_results_ingest(index_name: str | None = None, since: date = date(2017, 4, 1), symbols: list[str] | None = None,
                       echo: Callable[[str], None] | None = print, lists_only: bool = False,
                       exclude_index: str | None = None, workers: int = 1, reuse_lists_days: int = 3) -> dict:
    """workers > 1 prefetches XBRL files concurrently; all workers share the archive rate limit, and the first
    403/429 trips a circuit breaker that stops the job (resume later: downloads are cached and parsed filings
    are skipped). Filing lists stored within `reuse_lists_days` are reused instead of calling the NSE API again."""
    from concurrent.futures import ThreadPoolExecutor
    from mint.data.http import BlockedError
    """NSE quarterly results XBRL -> filings / filed_financials / filed_segments, plus `financials` rows with
    source='nse_xbrl' and available_at = exchange dissemination time (true point-in-time)."""
    from mint.data import xbrl_results
    cfg = load_config()
    index_name = index_name or cfg["universe"]["index"]
    nse = NseProvider()
    run_id = f"results-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    with connect() as con:
        repo.start_run(con, run_id, "ingest_results", "nse_xbrl")
        insts = repo.instruments(con, index_name)
        done = {r[0] for r in con.execute("SELECT filing_id FROM filings WHERE status = 'parsed' AND parser_version = ?",
                                          [xbrl_results.PARSER_VERSION]).fetchall()}
        known = {r[0] for r in con.execute("SELECT filing_id FROM filings").fetchall()}
        excluded = {i.instrument_id for i in repo.instruments(con, exclude_index)} if exclude_index else set()
    if symbols:
        insts = [i for i in insts if i.symbol in set(symbols)]
    insts = [i for i in insts if i.instrument_id not in excluded]
    stats = {"instruments": len(insts), "filings_parsed": 0, "filings_skipped_cached": 0, "filings_failed": 0,
             "bank_format": 0, "failures": []}
    blocked = None
    for n, inst in enumerate(insts, 1):
        if blocked:
            break
        rows = None if lists_only else _stored_lists(inst.instrument_id, reuse_lists_days)
        if rows is None:
            try:
                rows, _ = nse.results_filings(inst.symbol)
            except Exception as e:
                stats["failures"].append(f"{inst.symbol} list: {type(e).__name__}: {str(e)[:120]}")
                continue
        else:
            stats["lists_reused"] = stats.get("lists_reused", 0) + 1
        cands = xbrl_results.candidates_by_basis(rows, since)
        if lists_only:
            # record every filing's metadata and dissemination time (status 'listed'); XBRL is fetched later
            new = [f for opts in cands.values() for f in opts if f["filing_id"] not in known]
            if new:
                _store_listed(inst.instrument_id, new)
            stats["filings_listed"] = stats.get("filings_listed", 0) + len(new)
            _log(echo, f"[{n}/{len(insts)}] {inst.symbol}: {len(new)} filings listed")
            continue
        todo = [opts[0]["xbrl_url"] for opts in cands.values() if not any(o["filing_id"] in done for o in opts)]
        if workers > 1 and todo:
            try:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    list(pool.map(_prefetch(nse), todo))
            except BlockedError as e:
                blocked = str(e)
                stats["failures"].append(f"STOPPED (circuit breaker): {blocked}")
                _log(echo, f"circuit breaker tripped at {inst.symbol}: {blocked}")
                break
        cons_parsed: set = set()
        wcon_ctx = connect()            # one write connection per instrument (opening one per filing cost ~0.5 s)
        wcon = wcon_ctx.__enter__()
        for (period_end, basis), options in cands.items():
            if any(o["filing_id"] in done for o in options):
                stats["filings_skipped_cached"] += 1
                continue
            for f in options:  # first candidate that parses to a verified quarter wins
                status, warnings, parsed = "parsed", [], None
                try:
                    parsed = xbrl_results.parse(nse.xbrl(f["xbrl_url"]))
                    warnings = parsed.warnings
                    if parsed.period_end != f["period_end"]:
                        status = "failed"
                        warnings.append(f"XBRL period {parsed.period_end} != listed {f['period_end']}")
                    elif not parsed.is_quarter:
                        status = "failed"
                        warnings.append("current context is not a verified quarter")
                    elif not parsed.quarter:
                        status = "failed"
                        warnings.append("no mapped facts")
                except BlockedError as e:
                    blocked = str(e)
                    break
                except Exception as e:
                    status, warnings = "failed", [f"{type(e).__name__}: {str(e)[:200]}"]
                # the `financials` table (live analysis) keeps one basis per period: consolidated when it parsed
                to_fin = status == "parsed" and (basis == "consolidated" or period_end not in cons_parsed)
                _store_filing(inst.instrument_id, f, parsed, status, warnings, write_financials=to_fin, con=wcon)
                if status == "parsed" and basis == "consolidated":
                    cons_parsed.add(period_end)
                stats["filings_parsed" if status == "parsed" else "filings_failed"] += 1
                if status == "parsed":
                    stats["bank_format"] += int(parsed.is_bank_format)
                    break
            if blocked:
                stats["failures"].append(f"STOPPED (circuit breaker): {blocked}")
                _log(echo, f"circuit breaker tripped at {inst.symbol}: {blocked}")
                break
        wcon_ctx.__exit__(None, None, None)
        _log(echo, f"[{n}/{len(insts)}] {inst.symbol}: {len({k[0] for k in cands})} quarters since {since}")
    with connect() as con:
        repo.finish_run(con, run_id, "ok" if not stats["failures"] else "partial", stats["filings_parsed"],
                        stats["filings_failed"] + len(stats["failures"]), "\n".join(stats["failures"][:50]))
    return stats


def _prefetch(nse):
    def fetch(url: str):
        from mint.data.http import BlockedError
        try:
            nse.xbrl(url)            # lands in the gzip cache; parse happens sequentially afterwards
        except BlockedError:
            raise
        except Exception:
            pass                     # recorded when the sequential pass retries and fails
    return fetch


def _stored_lists(iid: str, max_age_days: int) -> list[dict] | None:
    """Filing metadata saved by an earlier run (e.g. --lists-only) if fresh enough; None means call the API."""
    with connect(read_only=True) as con:
        df = con.execute("SELECT filing_id, source, period_start, period_end, basis, audited, disseminated_at, xbrl_url, "
                         "retrieved_at FROM filings WHERE instrument_id = ?", [iid]).df()
    if df.empty or (pd.Timestamp.now(tz="UTC") - pd.to_datetime(df["retrieved_at"], utc=True).max()).days > max_age_days:
        return None
    def d(x):
        return None if pd.isna(x) else pd.Timestamp(x).date()
    return [{"filing_id": r.filing_id, "source": r.source, "period_start": d(r.period_start), "period_end": d(r.period_end),
             "basis": r.basis, "audited": r.audited, "disseminated_at": r.disseminated_at, "xbrl_url": r.xbrl_url,
             "symbol": None, "is_bank": False, "revised": False} for r in df.itertuples()]


def _bulk(con, table: str, df: pd.DataFrame) -> None:
    if df.empty:
        return
    con.register("_bulk_rows", df)
    con.execute(f"INSERT OR REPLACE INTO {table} BY NAME SELECT * FROM _bulk_rows")
    con.unregister("_bulk_rows")


def _store_listed(iid: str, filings: list[dict]) -> None:
    from mint.data import xbrl_results
    now = datetime.now(timezone.utc)
    with connect() as con:
        con.executemany("INSERT OR IGNORE INTO filings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [(f["filing_id"], iid, f["source"], f["period_start"], f["period_end"], f["basis"], f["audited"],
                          f["disseminated_at"], f["xbrl_url"], "listed", xbrl_results.PARSER_VERSION, None, now, "live")
                         for f in filings])


def _store_filing(iid: str, f: dict, parsed, status: str, warnings: list[str], write_financials: bool = True,
                  con=None) -> None:
    if con is None:
        with connect() as c:
            return _store_filing(iid, f, parsed, status, warnings, write_financials, con=c)
    from mint.data import xbrl_results
    now = datetime.now(timezone.utc)
    basis = (parsed.basis if parsed and parsed.basis else f["basis"])
    con.execute("INSERT OR REPLACE INTO filings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [f["filing_id"], iid, f["source"], (parsed.period_start if parsed else None) or f["period_start"],
                 f["period_end"], basis, f["audited"], f["disseminated_at"], f["xbrl_url"], status,
                 xbrl_results.PARSER_VERSION, "; ".join(warnings)[:1000] or None, now, "live"])
    # never leave values from an earlier parse of this filing/period behind
    con.execute("DELETE FROM filed_financials WHERE filing_id = ?", [f["filing_id"]])
    con.execute("DELETE FROM filed_segments WHERE filing_id = ?", [f["filing_id"]])
    if status != "parsed":
        return
    if write_financials:
        con.execute("DELETE FROM financials WHERE instrument_id = ? AND period_end = ? AND source = 'nse_xbrl'",
                    [iid, f["period_end"]])
    rows = pd.DataFrame([(f["filing_id"], iid, f["period_end"], kind, basis, m, float(v), f["disseminated_at"])
                         for kind, d in (("Q", parsed.quarter), ("YTD", parsed.ytd)) for m, v in d.items()],
                        columns=["filing_id", "instrument_id", "period_end", "period_kind", "basis", "metric", "value",
                                 "disseminated_at"])
    _bulk(con, "filed_financials", rows)
    segs = pd.DataFrame([(f["filing_id"], iid, f["period_end"], basis, s["name"][:200], s["revenue"], s["result"],
                          f["disseminated_at"]) for s in parsed.segments if s["name"]],
                        columns=["filing_id", "instrument_id", "period_end", "basis", "segment", "revenue", "result",
                                 "disseminated_at"]).drop_duplicates(["filing_id", "segment"])
    _bulk(con, "filed_segments", segs)
    fin = [{"instrument_id": iid, "period_end": f["period_end"], "period_type": "Q", "statement": "income",
            "metric": canon, "value": float(parsed.quarter[m]), "currency": "INR", "basis": basis or "unknown",
            "source": "nse_xbrl", "source_field": m, "retrieved_at": now, "available_at": f["disseminated_at"],
            "available_at_method": "exchange_dissemination", "origin": "live"}
           for m, canon in FILED_TO_CANONICAL.items() if m in parsed.quarter]
    if fin and write_financials:
        df = pd.DataFrame(fin)
        con.register("_fin", df)
        con.execute("INSERT OR REPLACE INTO financials BY NAME SELECT * FROM _fin")
        con.unregister("_fin")


def run_market_history_ingest(since: date = date(2016, 6, 1), until: date | None = None, workers: int = 4,
                              echo: Callable[[str], None] | None = print) -> dict:
    """Full-market EQ bhavcopy for every session since `since` (legacy format before Jul-2024, UDiFF after; each
    falls back to the other on 404), NSE corporate actions month by month, and symbol changes. Resumable: sessions
    already stored are skipped; downloads are cached."""
    from concurrent.futures import ThreadPoolExecutor
    from mint.data import market_history as mh
    from mint.data.http import BlockedError, FetchError
    nse = NseProvider()
    until = until or date.today()
    with connect(read_only=True) as con:
        have = {r[0] for r in con.execute("SELECT date FROM market_eod_sessions").fetchall()}
    days = [d.date() for d in pd.bdate_range(since, until) if d.date() not in have]
    stats = {"sessions_new": 0, "holidays_or_missing": 0, "rows": 0, "actions": 0, "symbol_changes": 0}

    def fetch(d: date):
        urls = [mh.udiff_url(d), mh.legacy_url(d)] if d >= date(2024, 7, 1) else [mh.legacy_url(d), mh.udiff_url(d)]
        for u in urls:
            try:
                content = nse.archive.get(u, cache=True)
            except BlockedError:
                raise
            except FetchError as e:
                if e.status == 404:
                    continue
                return d, None, f"{u}: {e}"
            parse = mh.parse_udiff_bhavcopy if "BhavCopy_NSE_CM" in u else mh.parse_legacy_bhavcopy
            try:
                return d, (u, parse(content)), None
            except Exception as e:  # one malformed file must not stop the history
                return d, None, f"{u}: parse {type(e).__name__}: {str(e)[:150]}"
        return d, None, "404"

    for start in range(0, len(days), 40):
        chunk = days[start:start + 40]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(fetch, chunk))
        with connect() as con:
            for d, got, err in results:
                if got is None:
                    stats["holidays_or_missing"] += 1
                    if err and err != "404":
                        stats.setdefault("errors", []).append(err)
                        _log(echo, f"  ! {err}")
                    continue
                url, df = got
                if df.empty:
                    continue
                con.register("_eod", df)
                con.execute("INSERT OR REPLACE INTO market_eod BY NAME SELECT * FROM _eod")
                con.unregister("_eod")
                con.execute("INSERT OR REPLACE INTO market_eod_sessions VALUES (?, ?, ?, ?)",
                            [d, url, len(df), datetime.now(timezone.utc)])
                stats["sessions_new"] += 1
                stats["rows"] += len(df)
        _log(echo, f"bhavcopy {chunk[0]}..{chunk[-1]}: total new sessions {stats['sessions_new']}")

    # corporate actions, one API call per month (API rate: 2 s)
    month = date(since.year, since.month, 1)
    while month <= until:
        nxt = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
        try:
            items = nse._api("corporates-corporateActions", {"index": "equities", "from_date": f"{month:%d-%m-%Y}",
                                                             "to_date": f"{(nxt - pd.Timedelta(days=1)):%d-%m-%Y}"})
            ca = mh.parse_corporate_actions(items if isinstance(items, list) else [])
            if not ca.empty:
                with connect() as con:
                    con.register("_ca", ca)
                    con.execute("INSERT OR REPLACE INTO nse_corporate_actions BY NAME SELECT * FROM _ca")
                    con.unregister("_ca")
                stats["actions"] += len(ca)
        except Exception as e:
            _log(echo, f"corporate actions {month:%Y-%m}: {type(e).__name__}: {str(e)[:120]}")
        month = nxt
    _log(echo, f"corporate actions: {stats['actions']}")
    sc = mh.parse_symbol_changes(nse.archive.get("https://nsearchives.nseindia.com/content/equities/symbolchange.csv"))
    with connect() as con:
        con.register("_sc", sc)
        con.execute("INSERT OR REPLACE INTO symbol_changes BY NAME SELECT * FROM _sc")
        con.unregister("_sc")
    stats["symbol_changes"] = len(sc)
    return stats


def run_master_ingest(echo: Callable[[str], None] | None = None, nse: NseProvider | None = None) -> dict:
    """Securities master: every NSE-listed equity from EQUITY_L.csv into `securities` (idempotent upsert)."""
    from mint.storage.db import init_db
    init_db()   # idempotent: creates the securities table on databases made before it existed
    nse = nse or NseProvider()
    run_id = f"master-{uuid.uuid4().hex[:8]}"
    with connect() as con:
        repo.start_run(con, run_id, "ingest-master", "nse")
    try:
        df, prov = nse.equity_master()
    except Exception as e:
        with connect() as con:
            repo.finish_run(con, run_id, "failed", 0, 1, f"{type(e).__name__}: {e}")
        raise
    with connect() as con:
        n = repo.upsert_securities(con, df, prov)
        total = con.execute("SELECT count(*) FROM securities").fetchone()[0]
        repo.finish_run(con, run_id, "ok", n, 0, f"{n} securities from {prov.source_ref}")
    series = df["series"].value_counts().to_dict()
    _log(echo, f"securities upserted: {n} (table now {total}); series {series}")
    return {"run_id": run_id, "rows": n, "table_rows": total, "series": series}
