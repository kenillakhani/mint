# Metric definitions

The implementations are in `src/mint/analytics/`. Every metric returns a value, `unavailable` (input missing) or
`undefined` (mathematically or economically meaningless), each with a reason.

## Fundamentals (`fundamentals.py`)

**Sources:**
- Quarterly P&L comes from NSE results XBRL where available (`source=nse_xbrl`, exchange-timestamped,
  consolidated if filed). Yahoo fills the remaining periods and metrics.
- Overlapping values are reconciled. Differences above 2% are flagged on the company page and the filing value is
  used.
- From filings:
  - operating income = profit before exceptional items and tax + finance costs − other income
  - EBIT = PBT + finance costs
  - net income = attributable to owners (consolidated) or total (standalone)

### Period definitions
| Metric | Definition | Undefined when |
|---|---|---|
| TTM *x* | Sum of the 4 latest quarters, each 80–100 days apart | Any gap. The reason names the missing quarter; nothing is interpolated |
| YoY growth | *x*ₜ / *x* of the quarter ending within ±10 days of one year earlier − 1 | Base ≤ 0 |
| QoQ growth | Against the quarter ending 80–100 days earlier | Base ≤ 0 |

### Annual ratios (latest fiscal year)
| Metric | Definition | Undefined when |
|---|---|---|
| Net / operating margin | Net income / revenue; operating income / revenue | Revenue ≤ 0 |
| ROE | FY net income / average of opening and closing equity (closing only if opening is missing; noted) | Equity ≤ 0 |
| ROCE | FY EBIT (or operating income) / (total assets − current liabilities) | Capital employed ≤ 0; financial companies |
| Debt / equity | Total debt / closing equity | Equity ≤ 0; financial companies |
| Interest coverage | EBIT / interest expense | Interest = 0 ("no interest expense reported"); financial companies |
| Cash conversion | Operating cash flow / net income | Net income ≤ 0 |

### Valuation
| Metric | Definition | Undefined when |
|---|---|---|
| P/E | Market cap / TTM net income (falls back to the latest FY, and the label says so) | Net income ≤ 0 |
| P/S, P/B | Market cap / revenue (TTM or FY); market cap / latest equity | Denominator ≤ 0 |
| EV | Market cap + total debt − cash. **Minority interest is not adjusted (v1).** | |
| EV/EBITDA | EV / EBITDA (TTM or FY) | EBITDA ≤ 0; financial companies |
| FCF yield | (OCF + capex, where Yahoo reports capex as negative) / market cap | |

"Financial companies" means the NSE industry is Financial Services, Banks, Insurance or NBFC.

## Technicals (`technicals.py`)
| Indicator | Definition |
|---|---|
| SMA(n), EMA(n) | EMA uses α = 2/(n+1), seeded at the first value |
| Wilder smoothing | Seed = simple mean of the first n values, then xₜ = xₜ₋₁ + (vₜ − xₜ₋₁)/n |
| RSI(14) | Wilder-smoothed gains and losses. All-gain gives 100; flat gives 50 |
| ATR(14) | Wilder-smoothed true range = max(H−L, \|H−Cₜ₋₁\|, \|L−Cₜ₋₁\|) |
| MACD | EMA12 − EMA26; signal EMA9; histogram is their difference |
| Swing pivots | Bar is the max (or min) of the 2k+1 window centred on it (k = 3); ties go to the first bar. The last k bars are never pivots (no look-ahead) |
| Relative strength | n-day return minus NIFTY n-day return (n = 63, 126) |
| Volume ratio | Today's volume / 20-day average volume up to yesterday |
| ADV | 20-day mean of close × volume, in INR |
| Trend | Uptrend if close > SMA50 > SMA200 and SMA200 is higher than 20 bars ago; downtrend is the mirror image; otherwise sideways |

## Score (`scoring.py`)
Each component is mapped linearly to 0–100 and clamped. The ranges are shown in the UI explanation.

| Component | Basis |
|---|---|
| Fundamental quality | ROE, operating margin, D/E, interest cover, cash conversion |
| Fundamental momentum (revenue growth) | Percentile of revenue YoY (latest quarter vs the same quarter a year earlier, same basis) in the universe: the form supported in H5r |
| Earnings surprise | Last surprise if within 100 days |
| Relative strength (momentum) | Percentile of the 126-session return ending 21 sessions ago (`mom_126_21`), the form supported in H1r |
| Trend | State plus distance from the 52-week high |
| Setup | Qualifying: 60 + 20 × (R:R − minimum), capped at 100. Below threshold: 25. No setup: 0 |
| Liquidity | log₁₀(ADV): ₹1 cr maps to 0, ₹100 cr to 100 |
| Valuation | Inverse P/E percentile among NSE-industry peers (needs ≥ 3), otherwise among the whole universe |

Weights (`config scoring.weights`) are evidence-driven:
- **1.0:** momentum and fundamental momentum, supported on an independent universe in iteration 5.
- **0.25 to 0.5:** setup, trend, quality, valuation and consensus surprise (not supported, or untested).

See `docs/hypotheses.md`. The composite is a weighted mean over the components that have data. It is **withheld** when coverage is below
`scoring.min_coverage` (0.5).
