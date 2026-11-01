"""Indian capital-gains tax model: rates by sale date, ST/LT split, set-off, exemption, carry-forward, and its
integration in the portfolio simulation."""

from datetime import date

import numpy as np
import pytest

import synth
from mint.backtest import factors
from mint.backtest import portfolio as pf
from mint.backtest.tax import TaxBook, fy_of, rates


def test_fy_and_rates():
    assert fy_of(date(2024, 3, 31)) == 2023 and fy_of(date(2024, 4, 1)) == 2024
    assert rates(date(2024, 7, 22)) == (0.15, 0.10) and rates(date(2024, 7, 23)) == (0.20, 0.125)


def test_short_term_gain_taxed_at_sale_date_rate():
    t = TaxBook(notional_capital_inr=1e9)
    t.buy("A", 1.0, 100.0, date(2023, 5, 1))
    t.sell("A", 1.0, 150.0, date(2023, 9, 1))
    assert t.settle_through(2024) == pytest.approx(50 * 0.15)


def test_long_term_with_exemption():
    t = TaxBook(notional_capital_inr=1_000_000)               # exemption Rs 1.25 lakh = 0.125 NAV units in FY2024
    t.buy("A", 1.0, 1.0, date(2022, 4, 1))
    t.sell("A", 1.0, 1.5, date(2024, 9, 1))                  # LT gain 0.5, taxable 0.375 at 12.5%
    assert t.settle_through(2025) == pytest.approx(0.375 * 0.125)


def test_losses_offset_and_carry_forward():
    t = TaxBook(notional_capital_inr=1e9)
    t.buy("A", 1.0, 100.0, date(2023, 5, 1)); t.sell("A", 1.0, 70.0, date(2023, 6, 1))     # ST loss 30
    t.buy("B", 1.0, 100.0, date(2023, 5, 1)); t.sell("B", 1.0, 120.0, date(2023, 7, 1))    # ST gain 20
    assert t.settle_through(2024) == 0.0                                                  # 10 carried forward
    t.buy("C", 1.0, 100.0, date(2024, 5, 1)); t.sell("C", 1.0, 125.0, date(2024, 8, 1))    # ST gain 25 at 20%
    assert t.settle_through(2025) == pytest.approx((25 - 10) * 0.20)


def test_fifo_lots():
    t = TaxBook(notional_capital_inr=1e9)
    t.buy("A", 1.0, 100.0, date(2021, 1, 1))
    t.buy("A", 1.0, 200.0, date(2023, 1, 1))
    t.sell("A", 1.0, 210.0, date(2023, 6, 1))                # sells the 2021 lot first: LT gain 110 at 10%
    assert t.settle_through(2024) == pytest.approx(110 * 0.10)


def test_buy_and_hold_defers_tax():
    """Holdings never change -> nothing is realised -> no tax (unrealised gains are not taxed)."""
    bars = {"NSE:A": synth.bars_from_closes(100 * 1.002 ** np.arange(800), start="2020-01-01"),
            "NSE:B": synth.bars_from_closes(100 * 1.001 ** np.arange(800), start="2020-01-01")}
    panel = factors.build_panel(bars, 0)
    sel = pf.top_fraction("mom_126_0", 0.5)
    pre = pf.simulate(panel, sel, panel.eligible, 0.0, 0.0, min_universe=2)
    post = pf.simulate(panel, sel, panel.eligible, 0.0, 0.0, min_universe=2, tax_book=TaxBook(notional_capital_inr=1e9))
    assert post.nav.iloc[-1] == pytest.approx(pre.nav.iloc[-1])


def test_rotating_winners_pay_tax():
    """Leadership alternates, so the portfolio sells winners and realises gains every few months."""
    t = np.arange(900)
    a = 100 * np.exp(0.0006 * t + 0.25 * np.sin(t / 60))
    b = 100 * np.exp(0.0006 * t - 0.25 * np.sin(t / 60))
    panel = factors.build_panel({"NSE:A": synth.bars_from_closes(a, start="2020-01-01"),
                                 "NSE:B": synth.bars_from_closes(b, start="2020-01-01")}, 0)
    sel = pf.top_fraction("mom_126_0", 0.5)
    book = TaxBook(notional_capital_inr=1e9)
    pre = pf.simulate(panel, sel, panel.eligible, 0.0, 0.0, min_universe=2)
    post = pf.simulate(panel, sel, panel.eligible, 0.0, 0.0, min_universe=2, tax_book=book)
    assert sum(book.paid.values()) > 0
    assert post.nav.iloc[-1] < pre.nav.iloc[-1]
