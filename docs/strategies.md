# Setup rules (v1)

The code is in `src/mint/analytics/setups.py`. Parameters live in `config/default.yaml → setups`. All rules use
completed daily bars only, and the latest bar is the decision bar.

These rules are hypotheses. **Backtested in iteration 2: no demonstrated edge** (see below). A qualifying status means
the stated conditions hold and the levels pass the filters, nothing more.

## Common to all setups
- **History:** at least 210 bars and valid SMA200 and ATR14, otherwise the status is `incomplete` and no levels
  are invented.
- **Entry:** the latest close, used as the reference. The next session's open may differ (gap risk is listed).
- **Net R:R:** computed on target 1, after round-trip Indian delivery costs and slippage (`risk.py`).
- **Filters:**
  - net R:R ≥ `risk.min_reward_risk` (2.0)
  - 20-day ADV ≥ `risk.min_adv_inr` (₹5 cr)
- **Outcome:** a setup that fails a filter is `below_threshold` and lists the reasons; it is never shown as
  qualifying.
- **Upcoming results:** results due within 8 weeks are added as a failure mode.

## Breakout from a tight base
- **Conditions:**
  - close > highest high of the prior 20 bars (the "breakout level")
  - base width (high − low)/high ≤ 15%
  - volume ≥ 1.5 × the 20-day average
  - close > SMA50
  - close no more than 1.5 ATR above the level (avoids chasing)
- **Stop:** breakout level − 1 ATR. A close back inside the base by more than 1 ATR is a failed breakout.
- **Targets:**
  - T1 is the nearest confirmed swing high above close + 0.5 ATR that lies below the measured move. Otherwise T1
    is the measured move.
  - The measured move is the breakout level + base height (base high − base low).

## Trend pullback
- **Conditions:**
  - uptrend: close > SMA200, SMA50 > SMA200, and SMA200 rising over 20 bars
  - close within 1 ATR of SMA20 or SMA50
  - close ≥ SMA50 − 1 ATR
  - RSI between 38 and 62
  - close > previous close (bounce)
- **Stop:** the lowest low of the last 15 bars − 0.25 ATR.
- **Target:**
  - the nearest confirmed swing high above close + 0.5 ATR, within 126 bars
  - if there is none (price near its highs): close + 3 ATR, labelled `atr_projection` (non-structural) and
    listed as a failure mode

## Observations from the first live run (NIFTY 100, 2026-10-29)
- **Counts:** 1 qualifying, 8 below threshold, 90 with no setup, 1 incomplete (VAML: 95 bars).
- **Pullbacks fail mostly on R:R.** The nearest overhead swing high is often close, while the 15-bar swing-low
  stop is wide.
- **What to explore with backtests, not by tuning on today's data:**
  - ATR-capped stops
  - targets beyond the first resistance
  - partial exits
- **Costs matter.** A synthetic pullback with gross R:R 3.0 nets 1.92 after STT, stamp duty and slippage.

## Backtest evidence (iteration 2, run `bt-20261029T143123-1e201a`)
- **Setup:** NIFTY 100 (current constituents), 2016-11 to 2026-10, next-open entry, 40-bar maximum hold, Indian
  costs. R is measured against planned risk. CIs are clustered by month.

| Rule (qualifying stream) | Trades | Win % | Expectancy R [95% CI] | Same-date random controls | Same-date uptrend controls | Edge vs uptrend [95% CI] |
|---|---|---|---|---|---|---|
| Breakout | 670 | 28.2 | −0.14 [−0.35, +0.07] | +0.02 | +0.01 | −0.14 [−0.29, +0.01] |
| Pullback | 312 | 32.1 | −0.06 [−0.27, +0.17] | −0.13 | −0.09 | +0.03 [−0.17, +0.25] |

### Robustness
These variants were all run as diagnostics and none changes the conclusion.

| Variant | Breakout | Pullback |
|---|---|---|
| Entry at signal close | −0.05R, edge vs random −0.14 | +0.05R, edge vs random +0.16 [−0.05, +0.39] |
| Cost-free | ≈ 0R, while controls are +0.11 to +0.13 | ≈ +0.07R |
| 80-bar hold | Edge vs uptrend −0.18 [−0.34, −0.01] | — |

### Readings
- **Breakouts select slightly *worse* trades than random same-day entries with identical brackets.** This is
  consistent across splits and variants. The CI touches zero in most cuts, so the honest summary is "no edge,
  possibly negative".
- **Pullbacks are indistinguishable from controls.**
- **The R:R ≥ 2 filter adds nothing.** Qualifying signals do no better than all detected setups (breakout −0.14 vs
  −0.12; pullback −0.06 vs −0.08). A high planned R:R mostly means a distant target and a low win rate (28–32%).
- **Costs and execution are material.** Costs take about 0.1R per trade, and next-open entry costs another ~0.1R
  against entering at the close.
- **Validation-split pullbacks** (+0.44R, n=75) and the test split (−0.42R, n=44) show how much single-period
  results swing. **Do not select rules on one split.**

**Implication:** the trade plans remain useful for defining risk (where am I wrong, what does the bracket cost),
but a "qualifying" status is not a reason to trade. New rules must beat the same-date controls before they are
weighted in the score. See `docs/roadmap.md`.
