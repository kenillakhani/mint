# Testing and validation

```bash
.venv/bin/pytest -q            # offline suite (no network), about 35 s: 200 tests as of iteration 6 (plus 4 live, incl. every page on the real DB)
.venv/bin/pytest -q -m live    # NSE archive, Yahoo, and a real `claude -p` structured-output call (~$0.03)
UPDATE_GOLDEN=1 .venv/bin/pytest tests/test_scenarios.py   # deliberate re-baseline after reviewing a behaviour change
```

## Suite layout
| File | Covers |
|---|---|
| `test_technicals.py` | SMA/EMA hand values, Wilder seed and recursion, RSI hand-computed and extremes, true range with gaps, ATR, pivots without look-ahead and tie handling, relative strength |
| `test_fundamentals.py` | Invalid denominators (zero, negative, NaN), growth on a negative base, TTM gap detection, YoY period matching, ratios on a known company, P/E on losses, financial-sector exclusions, zero interest |
| `test_risk_and_setups.py` | The spec's 100/95/110 → 2:1 example, costs reduce net R:R, invalid levels rejected, position sizing; breakout and pullback levels follow the documented rules; below threshold with reasons; downtrend gives no setup; short history is incomplete; liquidity filter; upcoming earnings listed as a failure mode |
| `test_normalize_quality.py` | Yahoo statement mapping with fallbacks and no NaN fill; availability matching; split adjustment of prices and volume; NSE bhavcopy, index CSV and announcement parsing from real saved samples; announcement classification and dedup; quality checks; placeholder-bar removal; discontinuity flags; source-conflict reporting |
| `test_storage_graph.py` | Idempotent schema and upserts, history replace vs append, analysis history kept; verified seeding; traversal path confidence, weakest status, direction sign, cycle safety, minimum-status filter |
| `test_ai.py` | Prompts render and schemas exist; validate, log and cache; schema violation rejected and logged; thesis citations to unknown fact IDs rejected; CLI adapter success, auth, rate limit, non-JSON and timeout classification (fake binary); sandbox flags present |
| `test_scenarios.py` | Reasoning scenarios (below), golden regression file `fixtures/golden_scenarios.json`, discovery with a fake AI |
| `test_backtest.py` | **Causality:** causal pivots equal pivots on truncated history; fast signals equal brute-force live evaluation bar by bar (3 datasets); rewriting future bars cannot change past signals. **Exits:** target, stop, same-bar tie counts as stop, gap through stop (< −1R), gap over target, entry gaps skipped, time exit, censoring, R on planned risk, costs. **Statistics:** hand-computed values, drawdown, clustered CI wider when trades cluster, bootstrap difference. **Orchestration:** controls are same date, different instrument and matched geometry; deterministic reruns; one open position at a time; chronological splits; persistence and UI |
| `test_factors.py` | Panel features are causal (future perturbation); fixed-horizon return uses the next open and the H-th close, with costs; a planted momentum effect is detected with monotone quintiles; a null universe gives no significant excess; rebalance periods do not overlap; earnings entry is the 2nd session after the IST event date, with dedup; event control is the same-date universe mean; deterministic block bootstrap; the pre-registered verdict rule; registry sizes match the pre-registration; `/hypotheses` renders |
| `test_filings.py` | XBRL parsing in both eras (quarter vs YTD, owners vs total incl. artefacts, derived lines, segments), entity-expansion attack rejected, half-year rejection, older bank format, filing lists and candidate selection, dissemination-time handling, the 15:30 IST availability cutoff, YoY/TTM/SUE hand values, no cross-basis comparisons, split-corrected market cap and gate, features invariant to future filings (and changed by them afterwards), H6 entry timing, registry size, storage |
| `test_portfolio.py` | Hand-computed initial-build costs and next-open timing, flat prices keep NAV, drift-only turnover, causal selection (rewritten future leaves past NAV unchanged), combo requires both features, metrics on a known series, the COMBO decision rule, runner + page on a seeded DB |
| `test_web_and_live.py` | Every page and API returns 200 on a seeded DB; command-bar routing; live checks (opt-in) |

## Reasoning scenarios (synthetic, deterministic)
| Scenario | Expected and asserted |
|---|---|
| Exceptional earnings plus breakout | Qualifying; surprise score 100; momentum > 60; upcoming results flagged |
| Strong revenue, weak cash conversion | Lower quality score than an otherwise identical peer |
| Excellent fundamentals, downtrend | `no_setup`, low trend score, high quality score |
| Strong chart, loss-making | Qualifies technically, but P/E is `undefined`, valuation missing, and composite lower than the earnings-quality peer |
| Stretched valuation vs industry peers | Lower valuation score than a cheaper peer; explanation names the peer set |
| Insufficient data | `incomplete`, score withheld (coverage < 50%) |
| Commodity price rise | Opposite directions for producer (positive) and consumer (negative) industries; all hypothesis status; untrusted wrapping present |
| Event with no listed exposure | No candidates, and a coverage gap reported |
| AI value-chain links | Stored as `speculative` or `hypothesis`, never `verified` |

## Fixtures
- `tests/synth.py`: synthetic bars and financials. They are obviously synthetic and only pin rule behaviour.
- `tests/fixtures/`: small real NSE samples (index CSV, 4 bhavcopy rows, 6 announcements), saved 2026-10-29 for
  parser tests. The universe fallback also uses the index CSV and labels it `origin=fixture`.

## Manual end-to-end checks run in iteration 1
1. `mint ingest` on NIFTY 100: 100/100 prices and fundamentals, 4,625 announcements, 5 bhavcopy sessions.
2. Yahoo vs NSE close: no conflicts above 0.5%. KOTAKBANK matched to the paisa on 5 sessions.
3. `mint analyze`: 1 qualifying, 8 below threshold, 90 no setup, 1 incomplete. The qualifying breakout was
   verified against NSE data.
4. `mint discover` (railway capex scenario, live Claude): 5 industries with mechanisms, 25 candidates, novelty
   assessed as "partly anticipated".
5. `mint research KOTAKBANK`: stance "watch". Every point cites fact or announcement IDs.
6. Web UI: all pages checked in a browser; the Discover form round-trip works (served from cache).

## Manual checks in iteration 2
- A real breakout trade (ADANIENSOL, signal 2025-04-17) reconciled by hand against daily bars: entry, stop exit
  and −1.29R all match.
- The first run exposed an R-normalisation flaw: a +1,790R control trade, caused by dividing by risk at the fill.
  It was fixed and the flawed run deleted.
- Equity curves checked against the summary (signal curve end −92R ≈ 670 × −0.14R).

## Manual checks in iteration 4
- **Reconciliation against Yahoo** over 924 overlapping values. It found three parser and data defects (fixed
  before any run) and a Yahoo currency error (INFY in USD). The remaining differences are definitional (revenue
  from operations vs "Total Revenue"; exceptional gains such as ITC's demerger).
- **Spot checks:** AXISBANK Q1 FY19 net profit ₹701 cr, TCS Q3 FY25 revenue ₹63,973 cr, RELIANCE segment mix sums
  to 100% from one filing.

## Known gaps
- **No portfolio-level backtest** (capital and concurrency). Survivorship bias in the universe (stated on every
  report).
- The composite score is not validated: its fundamental inputs are not point-in-time over 10 years.
- No tests yet for corporate-action adjustment against real split events. The demerger discontinuity is
  flagged, not fixed.
- The live tests depend on third-party availability and are excluded by default.
- No load or concurrency test of DuckDB locking between a running ingest and the web server.
- There is no AI-output quality evaluation beyond schema and citation checks. That needs a small labelled event set.
