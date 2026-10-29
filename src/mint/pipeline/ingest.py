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
