# Hypothesis registry

This document was pre-registered on 2026-10-29 and committed **before** any of these tests were run. Its git
history is the proof. Every configuration tried is listed here; none are added silently after seeing results.
Results are appended at the bottom without editing the protocol.

## Common protocol (applies to every hypothesis)
- **Universe:** NIFTY 100 current constituents (survivorship-biased, as stated on every report).
  - A stock is eligible on date *t* if it has at least 210 bars of history, valid SMA200/ATR, and 20-day ADV of
    at least ₹5 cr.
- **Timing:** the signal is computed at the close of *t* from data up to *t*. Entry is the **next session's
  open**. Exit is the close of the *H*-th session after entry (a fixed horizon, no stop: a factor test, not a
  trade plan).
- **Costs:** round-trip Indian delivery charges plus 10 bps slippage per side (`risk.py`) on every position,
  selected and control alike.
- **Control:** the equal-weight average of **all eligible stocks**, entered and exited on the same dates with the
  same costs.
- **Primary statistic:** mean excess net return per period, selected minus control.
  - Rebalance hypotheses: one period per rebalance date, every 21 sessions, so holding periods do not overlap.
    The CI is a moving-block bootstrap over periods (block of 3).
  - The event hypothesis: one observation per event; the CI is a bootstrap clustered by entry month.
- **Monotonicity check:** mean excess return by quintile of the signal (Q1 lowest to Q5 highest). This is
  reported, not used for selection.
- **Splits (signal date):**
  - train: up to 2023-03-31
  - validation: 2023-04-01 to 2024-12-31
  - test: 2025-01-01 onwards
- **Selection:** within each hypothesis, choose the configuration with the highest **train** mean excess. Only
  that configuration is evaluated on validation and test.
- **Verdict:**
  - **Supported:** chosen configuration has train t ≥ 2.0, **and** validation mean excess > 0, **and** test
    mean excess > 0.
  - **Inconclusive:** train t ≥ 2.0 but validation or test ≤ 0, or a CI dominated by a few periods.
  - **Not supported:** otherwise.
- **Multiple testing:** 15 configurations in total across 4 hypotheses. With this many tries, a train t ≥ 2 for
  the best of a grid is weak evidence on its own. The validation and test gates exist for that reason.

## H1: cross-sectional momentum
- **Literature:** Jegadeesh & Titman (1993). Evidence for Indian equities is reported in several studies
  (unverified here).
- **Signal:** total price return over `L` sessions ending `S` sessions before *t*. Select the top fraction `f`.
- **Grid (8):** `L` ∈ {126, 252}, `S` ∈ {0, 21}, `f` ∈ {0.1, 0.2}. Rebalance every 21 sessions, *H* = 21.
- **Note:** ranking by 126-day return equals ranking by the score's `relative_strength` component, because the
  benchmark return is the same for all stocks on a date. H1 with `L=126, S=0` therefore validates that component.

## H2: proximity to the 52-week high
- **Literature:** George & Hwang (2004).
- **Signal:** close / highest high of the last 252 sessions. Select the top fraction `f`.
- **Grid (2):** `f` ∈ {0.1, 0.2}. Rebalance every 21 sessions, *H* = 21.

## H3: post-earnings announcement drift (long side)
- **Literature:** Ball & Brown (1968); Bernard & Thomas (1989).
- **Event:** a Yahoo earnings event with both a reported EPS and a consensus estimate.
- **Entry:** the open of the **second** session after the event's IST date. This is conservative: provider
  timestamps can be imprecise, and the first reaction day is skipped deliberately.
- **Signal:** surprise % ≥ `k`. The control is the equal-weight universe entered on the same session.
- **Grid (4):** `k` ∈ {5, 10}, *H* ∈ {21, 42}.
- **Also reported, not used for selection:** events with surprise ≤ −`k` (expected to underperform).

## H4: trend filter (validates the score's `trend` component)
- **Signal:** stock in an uptrend (close > SMA50 > SMA200 and SMA200 above its level 20 sessions earlier).
- **Grid (1):** select all stocks in an uptrend. Rebalance every 21 sessions, *H* = 21.

## Pre-declared consequences for the composite score (`config scoring.weights`)
- **Setup weight → 0.25** (from 1.5). It stays visible but no longer drives the rank. Iteration 2 found no edge.
- **Relative strength:** supported or inconclusive under H1 (`L=126, S=0`) keeps 1.0. Not supported sets it to 0.25.
- **Trend:** supported or inconclusive under H4 keeps 1.0. Not supported sets it to 0.25.
- **Fundamental components** are unchanged. They cannot be tested until point-in-time fundamentals exist
  (iteration 4).
- **New components** come only from a **supported** hypothesis (H2, H3): weight 1.0.

## Results
*(appended after the runs; the protocol above is not edited)*
