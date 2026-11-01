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

### Run `hy-20261029T144115-89118a` (registry commit `7bb14ce`, engine commit `9fd02a2`), 2026-10-29
**Setup:**
- **Panel:** 2,470 sessions × 99 stocks (2016-11 to 2026-10).
- **Earnings:** 5,813 usable events.
- **Benchmark:** NIFTY 50 price return over the training window was about +75%. The test window (2025-01 to
  2026-10) was roughly flat.

**Results.** Monthly figures are mean excess per rebalance period. H3 is per event. CIs are 95%.

| Hypothesis | Chosen on train (grid) | Train | Validation | Test | Verdict |
|---|---|---|---|---|---|
| H1 momentum | `L126_S21_top10` (8) | +1.22% [+0.20, +2.36], t 2.16, n 66 | +0.93% [−0.57, +2.68], t 1.23, n 21 | **−1.22% [−2.08, −0.57], t −2.15**, n 20 | **inconclusive** |
| H2 near 52w high | `top20` (2) | +0.13%, t 0.30 | −0.30% | −0.16% | not supported |
| H3 post-earnings drift | `k10_H21` (4; all four negative on train) | −0.53%, t −1.42, n 513 | +0.51%, n 180 | +0.32%, n 179 | not supported |
| H4 trend filter | `uptrend_all` (1) | +0.06%, t 0.18 | +0.15% | −0.12% | not supported |

**Readings**
- **H1 momentum** shows a consistent cross-sectional ordering across the whole sample: quintiles run Q1 −0.32% to
  Q5 +0.47% per month.
  - It **reversed sharply in the test period** (2025–26). Train t ≈ 2.2 as the best of 8 configurations is close
    to what luck produces.
  - By the pre-registered rule it is **inconclusive**: worth re-testing as data accumulates and on a broader
    universe, not something to weight now.
- **H3 post-earnings drift:** with entry on the second session after the announcement, positive surprises did
  **not** outperform.
  - Negative surprises (≤ −10%, n 773) slightly underperformed: −0.57% [−1.24, +0.05].
  - Quintiles are not monotone. The drift, if any, is captured within the first session, or Yahoo consensus is
    too noisy.
- **H4:** an uptrend label on its own adds nothing. That matches iteration 2, where pullbacks in uptrends showed
  no edge.

**Consequences applied** (pre-declared rules; `config/default.yaml`):
- `setup` 1.5 → **0.25**
- `trend` 1.0 → **0.25**
- `relative_strength` 1.0 → **0.25**
  - The rule names H1's `L=126, S=0` configuration, which is the score's RS definition. That configuration's
    train t is 1.90, below the 2.0 gate.
  - The strict reading was applied rather than borrowing the H1-level "inconclusive" verdict from a different
    configuration. This interpretation is disclosed here.
- `earnings_surprise` (0.5) is **unchanged**. The pre-declared rules did not cover it, although H3 found no
  drift. That decision is left to the user.
- **Fundamental components** are unchanged; they are untestable until point-in-time fundamentals exist.
- **No new components** were added, because no hypothesis was supported.

---

# Iteration 4 registry: fundamental components (pre-registered 2026-11-01, before any run)

These tests use the **point-in-time** quarterly results parsed from NSE XBRL filings (`filings`, `filed_financials`).
They test the score's fundamental components. The common protocol above applies (universe, eligibility, next-open
entry, fixed horizon, costs, equal-weight eligible control, splits, train-only selection, verdict rule) with these
additions.

## Additional protocol
- **Availability:** a quarter's figures are usable at the close of decision date *t* only if the filing's
  exchange dissemination time is at or before **15:30 IST on *t***. Timestamps are those of the XBRL filing; the
  results PDF is sometimes earlier, so this errs late, never early.
- **One filing per quarter:** consolidated if the company files one, else standalone. Use the earliest
  dissemination of that quarter; later revisions are ignored.
- **Bank-format filings** have no revenue line in parser v1. Banks are excluded from revenue-based variants and
  included where net income and share counts exist.
- **Market cap at *t*** = Yahoo split-adjusted close × filing shares outstanding × the product of Yahoo split
  ratios with ex-date after *t*. This undoes the retroactive adjustment.
  - **Data-quality gate (fixed now):** an instrument is excluded from H8 if its latest computed market cap differs
    from the Yahoo market-cap snapshot by more than 25%.
- **Feature definitions** use Q, the latest quarter available at *t*, and Q−4, the same quarter a year earlier:
  - `rev_yoy` = revenue_Q / revenue_Q−4 − 1, undefined if the base ≤ 0.
  - `ni_yoy` = net income_Q / net income_Q−4 − 1, undefined if the base ≤ 0. Net income is owners' share when
    reported, else total.
  - `fm_composite` = mean of the cross-sectional percentile ranks of `rev_yoy` and `ni_yoy` on *t*. Both are
    required.
  - `sue_Q` = (NI_Q − NI_Q−4) / standard deviation of the previous up-to-8 seasonal differences
    (NI_q − NI_q−4). At least 4 are required; undefined if the deviation is 0.
  - `ttm_op_margin` = Σ operating income / Σ revenue over the 4 consecutive latest quarters (gaps make it
    undefined). Operating income is defined in `data/xbrl_results.py`.
  - `ttm_net_margin` = Σ net income / Σ revenue over the same 4 quarters.
  - `earnings_yield` = TTM net income / market cap. Negative values stay in the ranking, so they rank low.
  - `sales_yield` = TTM revenue / market cap.

## H5: fundamental momentum (validates the score's `fundamental_momentum`)
- **Signal:** rank on the chosen variable; select the top 20%. Rebalance every 21 sessions, *H* = 21.
- **Grid (3):** variable ∈ {`rev_yoy`, `ni_yoy`, `fm_composite`}.

## H6: earnings drift after actual-earnings surprises (SUE, true timestamps)
- **Literature:** Bernard & Thomas (1989), with actual reported earnings instead of the consensus used in H3.
- **Event:** a results filing.
- **Entry:** the open of the first session dated **after** the dissemination date (conservative for pre-open and
  intraday filings). Select if `sue` ≥ `k`.
- **Grid (4):** `k` ∈ {1.0, 2.0}, *H* ∈ {21, 42}.
- **Also reported, not used for selection:** `sue` ≤ −`k`.

## H7: profitability (a partial test of `fundamental_quality`; margins only, no balance sheet)
- **Signal:** top 20% by the chosen margin. Rebalance every 21 sessions, *H* = 21.
- **Grid (2):** variable ∈ {`ttm_op_margin`, `ttm_net_margin`}.

## H8: value (validates the score's `valuation`)
- **Signal:** top 20% by the chosen yield. Rebalance every 21 sessions, *H* = 21.
- **Grid (2):** variable ∈ {`earnings_yield`, `sales_yield`}.

Total: 11 configurations.

## Pre-declared consequences (`config scoring.weights`)
| Component | Supported or inconclusive | Not supported |
|---|---|---|
| `fundamental_momentum` (H5) | keep 1.0 | → 0.25 |
| `fundamental_quality` (H7, partial) | keep 1.0 | → 0.5 (balance-sheet parts untested) |
| `valuation` (H8) | keep 0.5 | → 0.25 |
| H6 | if supported, add a component `earnings_sue` at weight 0.5 computed from filings; otherwise nothing | |

- The consensus `earnings_surprise` weight stays the user's decision, whatever H6 shows.
- If every fundamental component ends up below 1.0, the composite is mostly liquidity and coverage. The UI must
  then label the score "unvalidated ranking" rather than imply evidence.

## Results (iteration 4)
*(appended after the run; the protocol above is not edited)*

### Iteration 4 addendum: data handling clarified before any run (2026-11-01)
Ingest validation against Yahoo found three data defects. The protocol's intent (one consistent figure per company
and quarter) is kept, and the mechanics are clarified **before any H5–H8 run**:
1. **Basis switching.** 56 of 100 companies file standalone quarters before FY2019-20 (when SEBI mandated
   quarterly consolidated results) and consolidated after.
   - Both bases are now ingested.
   - Every feature is computed **within one basis**. The consolidated value is used where defined, else the
     standalone value. Each is point-in-time from its own filing.
   - Growth, SUE and TTM never compare across bases.
2. **Owners' profit artefacts.** Some consolidated filings report the owners' share as exactly 0, or below 20% of
   a positive total (a minority figure in the owners field). Total profit is used instead (parser v3 and v4),
   with a warning.
3. **Half-year contexts.** Filings whose current context is not a quarter are rejected, and the next filing for
   that quarter is tried (parser v2).

H6 uses one event per company and quarter: the consolidated SUE when defined, else the standalone one.

### Run `hy-20261101T094711-182e1b` (registry `79b75c2` with addendum `75f0a5f`; engine `75f0a5f`), 2026-11-01
**Data:**
- **Filings:** 5,762 parsed NSE filings (2,757 consolidated and 3,005 standalone) for 97 stocks, quarters from
  Mar-2018. 5,737 quarters feed the features.
- **SUE events:** 2,182.
- **Market-cap gate (25%)** excluded BAJAJFINSV, BAJAJHLDNG and BHARTIARTL, each about 100% off Yahoo's snapshot
  (likely missing bonus records or partly-paid shares).
- **Usable windows:** with YoY needing four prior quarters, fundamental features exist from late 2018 (SUE from
  about 2020). The train window is therefore shorter than in iteration 3: 45–48 monthly periods.

| Hypothesis | Chosen on train (grid) | Train | Validation | Test | Verdict |
|---|---|---|---|---|---|
| H5 fundamental momentum | `rev_yoy` (3) | +0.08%, t 0.16, n 45 | +0.92% [+0.06, +1.81] | +1.08% [+0.30, +1.98], t 2.63 | not supported |
| H6 SUE drift | `k2_H21` (4; all four negative on train) | −1.92%, t −2.38, n 126 | −0.80% | +0.59% | not supported |
| H7 profitability | `ttm_op_margin` (2) | −0.40%, t −0.98 | +0.27% | +0.12% | not supported |
| H8 value | `sales_yield` (2) | +0.53%, t 0.71 | +0.34% | −0.03% | not supported |

**Readings (observations only; none is acted on)**
- **H6 ran in the opposite direction.** On train, stocks with large positive actual-earnings surprises
  *underperformed* after entry at the next session's open (`k1_H21`: −2.05%, t −4.15). Surprise quintiles are
  monotone the other way over all splits: Q1 +0.91% to Q5 −0.80%. This suggests the post-results gap at that open
  overshoots and then fades.
  - It is a **new hypothesis**, found by looking at these data. It must be pre-registered and tested on data that
    did not suggest it (for example a broader universe or future quarters) before it counts.
- **H5:** flat on train, positive on validation and test (only the top quintile stands out). By the rule it is
  not supported. It is worth re-testing as quarters accumulate, but choosing it now would be post-hoc selection.
- **H7:** higher margins slightly underperformed (net-margin variant t −2.63 on train). Quality was not rewarded
  among NIFTY 100 large caps over this window.

**Consequences applied** (pre-declared table): `fundamental_momentum` → 0.25, `fundamental_quality` → 0.5,
`valuation` → 0.25, and no SUE component. No component keeps a weight ≥ 1.0, so the UI now labels the composite
an **"unvalidated ranking"**, as pre-declared.

---

# Iteration 5 registry: independent-universe tests (pre-registered 2026-11-01, before any NIFTY 500 data was downloaded)

**Purpose:**
- Confirm or reject the two patterns seen in earlier runs (H1 momentum, inconclusive; H5 fundamental momentum,
  positive only after 2023).
- Test the reversal suggested by H6, on stocks that did **not** suggest it.

## Universe and controls
- **Universe "ex-100":** current NIFTY 500 constituents minus current NIFTY 100 constituents (about 400 stocks).
  - None of these stocks was used in iterations 1–4.
  - It is survivorship-biased in the same way (today's lists), probably more so for mid caps: stocks that fell out
    after declines are missing. This is stated on every report.
- **Eligibility:** as in the common protocol (≥ 210 bars, ADV20 ≥ ₹5 cr).
- **Liquidity-matched control** (replaces the plain equal-weight universe control in this registry):
  - On date *t*, eligible stocks are bucketed into quintiles of 60-session average traded value (₹), a size proxy.
  - Each selected stock is compared with the equal-weight mean return of its own bucket, same dates and costs.
  - Period excess = mean over selected stocks of (own return − own bucket's mean).
  - This keeps a mid/small-cap tilt from passing as signal.
- **Timing, costs, splits:** as in the common protocol (next-open entry unless stated; train ≤ 2023-03-31,
  validation ≤ 2024-12-31, test after).

## Confirmatory re-tests (no grid: the configuration is fixed in advance)
- **H1r momentum:** `L126_S21_top10` (the configuration chosen in iteration 3). Rebalance every 21 sessions,
  *H* = 21.
- **H5r fundamental momentum:** `rev_yoy` top 20% (chosen in iteration 4), point-in-time NSE filings, within-basis
  rules from the iteration-4 addendum. Rebalance every 21 sessions, *H* = 21.
- **Confirmatory verdict:**
  - **Supported:** full-period mean excess > 0 with t ≥ 2.0, **and** at least 2 of the 3 splits positive.
  - **Inconclusive:** full-period mean > 0 with t < 2.0.
  - **Not supported:** otherwise.

## New hypotheses (small grids, chosen on train, iteration-3 verdict rule)
- **H9a post-results reversal after negative actual-earnings surprises** (from the H6 quintile pattern on
  NIFTY 100):
  - Event: a results filing with `sue` ≤ −`k`.
  - Entry: the open of the first session dated after the dissemination date (the H6 timing). *H* = 21.
  - Grid (2): `k` ∈ {1.0, 2.0}.
  - The positive side (`sue` ≥ `k`, expected to underperform) is reported, not selected.
- **H9b post-results gap reversal** (price-only mechanism test):
  - Reaction session R: the first session whose open is after the results dissemination time. The time is the
    earliest dissemination across that quarter's filings, any basis.
  - Gap g = open(R) / close(R−1) − 1.
  - Event: g ≤ −`x`. Entry: the open of R+1 (the gap is known only after R opens). *H* = 21.
  - Grid (2): `x` ∈ {3%, 6%}.
  - The positive side (g ≥ +`x`) is reported, not selected.

Total: 2 confirmatory configurations + 4 new.

## Pre-declared consequences
Weights apply to the live NIFTY 100 ranking only when the ex-100 result agrees in sign with the NIFTY 100 result
already measured: H1 full-period mean excess for `L126_S21_top10`, H5 for `rev_yoy`.

| Test | Supported (and sign agrees on NIFTY 100) | Inconclusive (and sign agrees) | Otherwise |
|---|---|---|---|
| H1r | `relative_strength` → 1.0, and its definition changes to 126-day return skipping the last 21 sessions (the tested form) | → 0.5 (definition changes the same way) | stays 0.25 |
| H5r | `fundamental_momentum` → 1.0 | → 0.5 | stays 0.25 |
| H9a / H9b | a "post-results reversal" note on company pages after qualifying events, linking to the evidence. **Not** a score component | nothing | nothing |

## Results (iteration 5)
*(appended after the runs; the protocol above is not edited)*

### Run `hy-20261101T104324-46c1f3` (registry `712f140`, engine `fae4b3a`), 2026-11-01: price-based tests
**Data:** NIFTY 500 prices (499 of 501), 10 years. Ex-100 universe: 391 eligible-over-time stocks. Filing
timestamps for 20,005 ex-100 filings. H5r and H9a are **pending data** (ex-100 XBRL backfill in progress).

**H1r momentum (confirmatory, `L126_S21_top10`, liquidity-matched): SUPPORTED**

| | n | Mean excess / month | 95% CI | t |
|---|---|---|---|---|
| Full period | 107 | **+1.54%** | [+0.74, +2.08] | **4.31** |
| Train | 66 | +1.60% | [+0.68, +2.24] | 3.24 |
| Validation | 21 | +1.47% | [−0.23, +3.21] | 1.79 |
| Test | 20 | +1.44% | [−0.06, +2.41] | 2.50 |

- **Quintiles** (all splits, matched excess %/month): Q1 −0.76, Q2 −0.13, Q3 −0.30, Q4 +0.07, Q5 +1.13.
- **NIFTY 100 reference** (`hy-20261029T144115-89118a`): +0.71% (t 1.77). The **sign agrees**.
- **Caveats:**
  - Survivorship bias. Mid caps that fell out of the NIFTY 500 are missing. That can inflate the top quintile
    (later collapses are absent) or the bottom quintile (the worst losers are absent), so the direction is
    ambiguous.
  - The 2025–26 test period is the same calendar period that was negative for NIFTY 100 momentum. On mid caps it
    was positive.

**H9b negative gap reversal: NOT SUPPORTED** (chosen `x6`; train −0.94%, t −0.48; validation −0.15%; test −0.85%)
- Gaps continue rather than reverse. Quintiles of the gap run from −0.67% (Q1, biggest down-gaps) to +0.22% (Q5).
- **Opposite-side check:** gap ≥ +6% gives **+3.98%/month (t 3.48, n 170)**.
- Post-results **gap continuation** is recorded as a **new candidate**. It is not acted on until it has its own
  pre-registered test on independent data, for example quarters disseminated after 2026-11-01.

**Consequences applied** (pre-declared): `relative_strength` → **1.0**, redefined as the 126-session return
skipping the last 21 sessions (`mom_126_21`). H9b: no note added.

### Iteration 5 addendum: data validation before H5r / H9a (2026-11-01)
Per project rules the ex-100 filings were spot-checked against Yahoo before running the XBRL-based tests (12 random
stocks, 115 values).
- Net income agreed within 2% on 93% of values. Revenue differences are definitional: refiners such as OIL and
  CHENNPETRO report revenue including excise duty.
- **New defect:** in 21% of consolidated quarters (2,143 of 10,387) owners' profit is more than 20% away from total
  profit. Many are genuine (BAJAJFINSV has about 50% minority interest). Others are filer errors (BALKRISIND
  reports minority interest 0 with owners ≠ total, sometimes owners > total).
- **Parser v5** decides with the accounting identity owners + non-controlling interest = total profit (within 1%):
  owners' share if it holds, total profit if it fails. Without an NCI line, the v3/v4 safeguards apply plus
  "owners above a positive total → total".
- All filings, NIFTY 100 and ex-100, are re-parsed from cache with v5 **before** H5r and H9a run.
- **Iteration-4 caveat:** the iteration-4 run (H5–H8) used parser v4, which still contained some of these owners
  errors. Its recorded results stand as run; a v5 re-run would be a new, labelled run.

### Run `hy-20261101T150808-5b47e9` (registry `712f140` with addendum `186e54f`; parser v5), 2026-11-01: XBRL-based tests
**Data:** 25,023 parsed filings (parser v5) for 479 stocks. 358 ex-100 stocks have ≥ 8 quarters (gate: 200).
9,284 SUE events and 13,489 gap events. H1r and H9b reproduce the earlier price-based run exactly.

**H5r fundamental momentum (confirmatory, `rev_yoy` top 20%, liquidity-matched): SUPPORTED**

| | n | Mean excess / month | 95% CI | t |
|---|---|---|---|---|
| Full period | 87 | **+0.65%** | [+0.19, +1.03] | **2.90** |
| Train | 46 | +0.72% | [−0.04, +1.32] | 1.96 |
| Validation | 21 | +0.48% | [+0.07, +1.30] | 1.26 |
| Test | 20 | +0.68% | [−0.04, +1.40] | 2.18 |

- **Quintiles:** Q1 −0.30, Q2 −0.04, Q3 +0.04, Q4 +0.30, Q5 +0.65 (monotone).
- **NIFTY 100 reference** (`hy-20261101T094711-182e1b`): +0.52% (t 1.66). The **sign agrees**. Revenue is
  unaffected by the parser v5 change.

**H9a negative-SUE reversal: NOT SUPPORTED** (chosen `k1`; train −0.13%, validation +0.30%, test +0.32%; all
|t| < 0.6).
- The positive-SUE side is also flat (−0.08%, n 2,093).
- **The iteration-4 NIFTY 100 reversal did not replicate on independent stocks.** This is the reason new patterns
  are only accepted after a separate test.

**Consequences applied** (pre-declared): `fundamental_momentum` → **1.0**.
- **Open point:** the live component blends revenue YoY, net-income YoY and margin change, and only revenue YoY was
  tested. The rule sets only the weight. Redefining the component to the tested form is a user decision.

H9a and H9b: no note added.

### User decision, 2026-11-01: `fundamental_momentum` redefined to the tested form
The user chose to redefine the score component to match what H5r tested. It is now the **percentile of
year-on-year revenue growth** (latest quarter vs the same quarter a year earlier, within one reporting basis)
across the universe, at weight 1.0. Previously it blended revenue YoY, net-income YoY and margin change.
Net-income growth and margin change remain visible on company pages but no longer feed the score.

---

# Iteration 6 registry: portfolio simulation of the supported signals (pre-registered 2026-11-01, before any run)

**Purpose:**
- Measure what the two supported signals (H1r momentum, H5r revenue growth) deliver as **implementable portfolios**,
  with turnover, costs and drawdowns, rather than per-period cross-sectional excess.
- Decide whether a combined signal deserves a place in the screen.

## Common specification (fixed)
- **Universes** (both reported):
  - **ex-100**: the independent universe of iteration 5. This is the primary universe.
  - **N500**: all current NIFTY 500 constituents, for information.
  - Eligibility as in the common protocol (≥ 210 bars, ADV20 ≥ ₹5 cr). Survivorship-biased, as stated.
- **Rebalance:** every 21 sessions from the first date with ≥ 30 eligible stocks having the signal.
  - Signals are computed at the close of the rebalance date *t*; trades execute at the **open of *t*+1**.
  - Positions are held until the next rebalance's open.
- **Weights:** equal weight across selected stocks; no leverage, no cash buffer. A stock without a bar on an open
  is held at its last price until it trades.
- **Costs:** per-side cost from `risk.py` at the trade price (≈ 0.22% per side incl. 10 bps slippage), charged on
  traded value at every rebalance, including the initial build.
- **NAV:** marked daily at closes. Returns are price returns (dividends not included, which is conservative for
  all portfolios alike).
- **Benchmarks:**
  - **EW**: an equal-weight portfolio of all eligible stocks of the same universe, same rebalance dates and costs.
  - **NIFTY 50** price index, for context only.

## Portfolios
| Id | Selection at each rebalance |
|---|---|
| P1 MOM10 | top 10% by `mom_126_21` (H1r form) |
| P2 GROW20 | top 20% by point-in-time `rev_yoy` (H5r form; within-basis, 15:30 IST availability) |
| P3 COMBO10 | top 10% by the mean of the two cross-sectional percentiles (both required) |

## Reported metrics (per universe, full period and per split; splits as before)
- CAGR, annualised volatility, Sharpe (rf = 0), maximum drawdown.
- Annual one-way turnover and cost drag (%/year).
- Monthly excess vs EW: mean, t (moving-block bootstrap CI), hit rate.

## Decision rules (fixed now)
- **P1 and P2 are reported, not re-judged.** Their signals are already supported. If either has a **negative
  full-period net excess vs EW** on ex-100, the screen must say so prominently ("cost drag exceeds the edge").
- **P3 COMBO10** is shown in the screen as a third list only if, on ex-100:
  - its full-period monthly excess vs EW has t ≥ 2.0,
  - **and** at least 2 of 3 splits are positive,
  - **and** its full-period Sharpe exceeds both P1's and P2's.

  Otherwise the screen shows the two single-signal lists only.
- No parameter in this section is tuned after seeing results. Any variant run afterwards is labelled exploratory.

## Results (iteration 6)
*(appended after the run; the protocol above is not edited)*

### Run `pf-20261101T160836-5f735c` (registry `3bd7d10`, engine `60d69ea`), 2026-11-01
- **Window:** 2019-05 to 2026-10, starting when both signals exist for ≥ 30 eligible stocks.
- **Costs:** 0.219% buy / 0.222% sell per side.
- **Excess** is per 21-session period vs the equal-weight (EW) portfolio of the same universe, after costs.

**ex-100 (primary)**

| Portfolio | CAGR | Sharpe | Max DD | Turnover/yr | Cost drag/yr | Excess vs EW / period (t) | Train / Val / Test excess |
|---|---|---|---|---|---|---|---|
| P1 MOM10 | 40.1% | 1.50 | 34.5% | 472% | 2.11% | +1.09% (3.26) | +0.75 / +1.37 / +1.54 |
| P2 GROW20 | 34.2% | 1.46 | 40.5% | 302% | 1.36% | +0.70% (3.15) | +0.74 / +0.64 / +0.67 |
| P3 COMBO10 | 43.2% | 1.60 | 39.2% | 440% | 1.97% | +1.31% (3.85) | +1.09 / +1.46 / +1.66 |
| EW | 24.0% | 1.19 | 41.1% | | | | |
| NIFTY 50 (price) | 10.1% | 0.64 | 38.4% | | | | |

**N500 (information):**
- Excess vs EW: P1 +0.93% (t 2.50), P2 +0.74% (t 3.50), P3 +1.13% (t 3.71).
- EW CAGR 24.5%; NIFTY 50 10.4%.

**Decisions (pre-declared rules):**
- **COMBO10: show.** On ex-100: t 3.85 ≥ 2, all three splits positive, Sharpe 1.60 > 1.50 (P1) and > 1.46 (P2).
- **Negative net excess:** none.

**Critical caveats**
- **Absolute returns are not credible.** The EW universe itself compounds 24%/year vs NIFTY 50's 10% over the same
  window. Most of that gap is survivorship: today's NIFTY 500 lists the stocks that grew into it. Only the
  **excess over EW** (which shares the bias) is evidence, and even that may be partly inflated if survivorship
  interacts with momentum or growth.
- **Drawdowns of 35–40%** (the 2020 crash is in the window) and **turnover of 3–5× a year** make this a
  high-volatility, high-activity strategy. Costs are included; taxes (short-term capital gains) are not.
- **The 2024 validation period was an exceptional mid-cap boom** (EW +63% CAGR). Test-period (2025–26) absolute
  CAGRs were modest: P1 14.9%, P3 14.8%, EW 0.6%.
- These are simulations on historical data. They are not a forecast or a recommendation.

---

# Iteration 7 registry: survivorship-safe re-test (pre-registered 2026-11-01, before downloading the market history)

**Purpose:** iterations 5–6 used **today's** NIFTY 500 constituents applied to the past, which flatters any strategy
(the EW benchmark compounded 24%/yr vs NIFTY 50's 10%). This registry re-tests the supported signals on a
**point-in-time** universe built from the full market, including stocks that later fell, merged or delisted.

## Data (fixed rules)
- **Prices:** NSE daily bhavcopy for **every** traded equity (series EQ) from 2016-06-01: legacy `cmDDMMMYYYYbhav`
  files and UDiFF files. These are unadjusted official prices.
- **Corporate actions:** NSE `corporates-corporateActions` for all companies, month by month. Back-adjustment
  factors, with dividends ignored (price returns, as before):
  - "Bonus a:b" → (a+b)/b
  - "Split/Sub-division from Rs X to Rs Y" → X/Y
  - "Consolidation from Rs X to Rs Y" → X/Y (< 1)
  - Other actions (rights, demergers, schemes) carry no parsed factor.
- **Symbol continuity:** NSE `symbolchange.csv` links renamed symbols into one series.
- **Unexplained breaks:** an adjusted one-day close-to-close move below −50% or above +100% with no parsed action
  on that date.
  - **Primary treatment:** that day's return is set to 0 (the series is spliced; the event is flagged).
  - **Sensitivity treatment:** the raw move is kept.
  - Conclusions must hold under **both**.

## Universe (point-in-time)
- On each decision date *t*, take stocks with ≥ 126 sessions of EQ trading history up to *t*. Rank them by the
  **median daily traded value over the last 126 sessions**.
  - **U500**: ranks 1–500.
  - **PIT-ex100**: ranks 101–500. This is the primary universe, the point-in-time analogue of "outside the large
    caps".
- Eligibility also needs 20-day average traded value ≥ ₹5 cr (as before) and a valid signal.
- **Controls:** liquidity-matched (quintiles of the same 126-session median traded value) for cross-sectional
  excess. EW benchmark of the same universe for portfolios. The engine, timing and costs are those of iteration 6.

## Tests (configurations fixed; no grid)
- **S1 momentum:** `mom_126_21` from adjusted prices, top 10%. This is the H1r form and the P1 portfolio.
- **S2 revenue growth:** `rev_yoy` from point-in-time filings, top 20%. This is the H5r form and the P2 portfolio.
  It runs **only after** results filings are ingested for every symbol that ever enters PIT-ex100; until then it
  is reported as "pending data".
- **S3 combined:** top 10% by mean percentile (P3), under the same condition as S2.

For each test, report on PIT-ex100 and U500, primary and sensitivity treatments:
- the iteration-5 cross-sectional statistic (liquidity-matched excess, t, splits)
- the iteration-6 portfolio metrics (excess vs EW, t, Sharpe, drawdown, turnover, costs)

## Verdict and pre-declared consequences (primary universe PIT-ex100)
- **Survives:**
  - portfolio excess vs EW has t ≥ 2.0 and ≥ 2 of 3 splits positive under the primary treatment
  - **and** the sensitivity treatment's full-period excess has the same sign
- **Weakened:** full-period excess > 0 but the survival rule fails.
- **Fails:** full-period excess ≤ 0 under the primary treatment.

| Signal | Survives | Weakened | Fails |
|---|---|---|---|
| S1 → `relative_strength` | keep 1.0 | → 0.5, and the screen warns on P1 | → 0.25, and the screen hides P1 behind a warning |
| S2 → `fundamental_momentum` | keep 1.0 | → 0.5, and the screen warns on P2 | → 0.25, and the screen hides P2 behind a warning |
| S3 | P3 stays visible only if it survives **and** meets the iteration-6 COMBO rule on PIT data | | |

- **Shrinkage** (PIT excess / iteration-6 excess) is reported for each signal.

## Results (iteration 7)
*(appended after the runs; the protocol above is not edited)*
