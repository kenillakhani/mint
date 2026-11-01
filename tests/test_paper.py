"""Forward paper tracking: 21-session cadence, frozen members, valuation from the recorded schedule."""

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

import synth
from mint.core.models import Instrument, Provenance
from mint.storage import repo
from mint.storage.db import connect


def seed(n_days=300):
    prov = Provenance(source="yahoo", retrieved_at=datetime.now(timezone.utc))
    ids = [f"NSE:S{i}" for i in range(6)]
    with connect() as con:
        for k, i in enumerate(ids):
            repo.upsert_bars(con, i, synth.bars_from_closes(100 * (1 + 0.001 * k) ** np.arange(n_days), start="2026-01-01"),
                             "split_adjusted", prov)
    return ids


def save_screen(as_of, members):
    with connect() as con:
        for i, flags in members.items():
            repo.save_analysis(con, i, as_of, "no_setup", 50.0,
                               {"instrument_id": i, "symbol": i[4:], "as_of": as_of,
                                "screen": {"eligible": True, "P1_MOM10": "P1" in flags, "P2_GROW20": "P2" in flags,
                                           "P3_COMBO10": "P3" in flags}})


def test_record_cadence_and_frozen_members(db):
    from mint.pipeline import paper
    ids = seed()
    dates = pd.bdate_range("2026-01-01", periods=300)
    d0, d10, d25 = (str(dates[k].date()) for k in (100, 110, 125))
    save_screen(d0, {ids[0]: "P1 P3", ids[1]: "P2", ids[2]: ""})
    assert paper.record()["recorded"]
    save_screen(d10, {ids[3]: "P1", ids[1]: "P2", ids[2]: ""})
    r = paper.record()
    assert not r["recorded"] and r["next_due_in_sessions"] == 11          # only 10 sessions later
    save_screen(d25, {ids[3]: "P1", ids[1]: "P2", ids[2]: ""})
    assert paper.record()["recorded"]
    with connect(read_only=True) as con:
        dec = paper.decisions(con)
    first = dec[dec["decision_date"] == pd.Timestamp(d0)]
    assert set(first[first.portfolio == "P1_MOM10"]["instrument_id"]) == {ids[0]}     # frozen, never rewritten


def test_nav_from_recorded_schedule(db):
    from mint.pipeline import paper
    ids = seed()
    dates = pd.bdate_range("2026-01-01", periods=300)
    save_screen(str(dates[100].date()), {ids[5]: "P1", ids[0]: "P2", ids[2]: "P3"})
    paper.record()
    res = paper.nav()
    p1, p2 = res["portfolios"]["P1_MOM10"], res["portfolios"]["P2_GROW20"]
    assert p1["return_pct"] > p2["return_pct"]          # S5 grows fastest, S0 is flat
    assert res["start"] == str(dates[100].date())
    from fastapi.testclient import TestClient
    from mint.web.app import app
    page = TestClient(app).get("/lab/paper")
    assert page.status_code == 200 and "Hypothetical" in page.text
