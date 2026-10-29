# 0007: Event-study backtest with same-date controls

**Status:** accepted, 2026-10-29

## Context
We need to know whether the iteration-1 setup rules carry an edge, without look-ahead and without re-implementing
the rules a second time. Vectorised engines (vectorbt, backtesting.py) would require porting the rules to their
DSL, and a second implementation can silently drift from the live code.

## Decision
- **Same code as live.** The backtest calls `setups.evaluate()` on history truncated at each decision bar.
  - Precomputed indicators are causal.
  - Swing pivots are masked to what was confirmed at that bar (`causal_pivots`).
  - A vectorised necessary-condition prefilter keeps it fast: about 20 s for 100 stocks × 10 years.
  - Tests prove bar-by-bar equivalence with brute-force live evaluation, and that rewriting future bars cannot
    change past signals.
- **Execution assumptions:**
  - Signal at the close, entry at the next open.
  - Exits: gap-aware stop and target, same-bar ties count as stops, time exit after `max_hold` bars, open trades
    at the end of the data are censored.
  - Indian costs on both legs.
- **R definition:** P&L / planned risk (signal close − stop), which is how the position is sized. Normalising by
  risk at the fill produced a +1,790R outlier in the first run (next open ₹0.29 above the stop), so we rejected it.
- **Controls:** for every signal, K random other instruments on the **same date** with the **same geometry**
  (stop distance in ATR units, same reward/risk multiple), drawn either from all instruments or only those in an
  uptrend. This isolates the selection skill of the rule from market regime and bracket geometry.
- **Statistics:** expectancy with a 95% CI from a bootstrap clustered by signal month; edge vs controls with
  months resampled jointly; chronological train/validation/test splits; NIFTY return per split for context.
- **Reproducibility:** each run stores its params (including a config snapshot), a data fingerprint, the code
  version, deterministic trade IDs and every trade.

## Consequences
- An honest per-trade answer ("does this rule select better trades than chance on the same day?").
- **Not answered yet:** portfolio-level questions (capital constraints, concurrent positions, compounding). Add
  them via vectorbt when a rule shows per-trade edge.
- **Survivorship bias remains** (current constituents only). It is stated on every report, and constituent
  snapshots now accumulate in `index_membership_history`.
