# Iteration 1 research: ecosystem, Bloomberg workflows, recommendation

Checked 2026-10-29. Repository facts come from the GitHub API and PyPI, queried that day. Claims we could not
verify are marked *(unverified)*.

## 1. Bloomberg Terminal: what to reproduce

This section draws on Bloomberg's publicly documented functions and general knowledge of terminal workflows. It
was **not** re-verified against Bloomberg documentation in this session. What matters is the analytical pattern
behind each function, not the interface.

| Bloomberg function (public mnemonic) | Underlying capability | MINT equivalent |
|---|---|---|
| DES / company overview | Identity, business description, key stats on one screen | Company page header and panels (v1) |
| GP / G (charts) | Interactive price history with studies | Company chart (lightweight-charts) with SMAs and plan levels (v1) |
| FA (financial analysis) | Normalised statements, ratios, history, adjustable definitions | `analytics/fundamentals.py`, quarterly table and ratios (v1) |
| EE / ERN / EVTS (earnings, events) | Estimates vs actuals, surprise, event calendar | Yahoo EPS consensus and surprise, next results date (v1). A results-filing parser is next |
| RV (relative valuation) | Peer comparison tables | Peers panel by NSE industry (v1). Business-similarity peers are on the roadmap |
| SPLC (supply chain) | Quantified supplier and customer links with revenue exposure | Relationship graph (v1 schema). Exposure data is the key gap |
| CN / TOP / NI (news) | Company news, top stories, filtered newswires | NSE filings feed with materiality (v1). News RSS is next |
| EQS (equity screening) | Screens over fundamentals and technicals | Overview table and setups (v1). A user-defined screen DSL comes later |
| ALRT (alerts) | Price, news and event alerts | Not built yet. Analysis snapshots already record what was flagged and when |
| HDS / ownership | Holders, changes, insider activity | Not built yet: NSE shareholding pattern XBRL (Reg 31) |
| BQL / BQNT | Programmatic, point-in-time data queries | DuckDB plus Python API. Point-in-time columns exist; queries come later |
| Launchpad, linked panels, `<GO>` command line | Dense multi-panel layout, keyboard navigation, linked context | Command bar (`/`, symbol ⏎, OPP, NEWS…). Pages cross-link |

Bloomberg's real moat is **breadth and cleanliness of licensed data**: estimates, supply-chain revenue shares and
real-time news. That cannot be reproduced for free. MINT is designed to be honest about coverage instead of
implying parity.

## 2. Open-source components

Full notes are in the subagent report summarised here.

| Component | Licence | India | Verdict | Reason |
|---|---|---|---|---|
| OpenBB ODP 5.0 (moved to Apache-2.0 from AGPL) | Apache-2.0 | Indirect only (`.NS` via yfinance extension) | Borrow ideas | Heavy (36 deps). No NSE provider. Its typed fetcher/provider pattern inspired our `providers/base.py` |
| microsoft/qlib 0.9.x | MIT | Yahoo collector `--region IN` | Borrow ideas / later | Point-in-time DB only has a China collector. Expression engine and storage layout are useful references for the backtest milestone |
| TradingAgents (LangGraph multi-agent) | Apache-2.0 | `.NS` via yfinance | Borrow ideas | Agents debate over LLM-fetched data. We keep data deterministic and use AI only for interpretation |
| QuantConnect LEAN | Apache-2.0 | Zerodha/Samco brokerages; bring your own data | Avoid (now) | C# plus Docker, too heavy for a local research loop |
| vectorbt 1.2 | Apache-2.0 + Commons Clause | n/a | **Adopt for backtesting milestone** | Fast vectorised research. The Commons Clause is fine for personal use but blocks reselling |
| backtesting.py 0.6 | AGPL-3.0 | n/a | Borrow ideas | AGPL. Its clean `Strategy` API is a model for ours |
| PKScreener | MIT | NSE-native | Borrow scanner ideas (VCP, NR4/7) | Hard pins (numpy 1.26, pandas<2.3) conflict with a modern stack |
| jugaad-data / nsepython / nselib | none / GPL-3.0 / Apache-2.0 | NSE scrapers | Not adopted | Licence unclear or copyleft, recurring breakage. We call stable NSE archive files directly |
| yfinance 1.7 | Apache-2.0 (data: Yahoo ToS, personal) | `.NS` / `.BO` | **Adopted as secondary** | Fast history and statements. Cross-checked against NSE |
| TA-Lib 0.8 / pandas-ta-classic | BSD / MIT | n/a | Not needed yet | The indicators v1 needs are short and fully unit-tested in-house. Revisit if we add many |
| TradingView lightweight-charts 4.2.3 | Apache-2.0 | n/a | **Adopted** (vendored, attribution shown) | Best-in-class financial charts with no build step |
| jakeschincariol/day-trader-skill | MIT | US intraday only | Borrow ideas, do not install | Brand-new repo with unusual star velocity. Ships an order-placing broker workflow and shell use. Ideas taken: bootstrap outcome simulator (P(target first) vs breakeven 1/(1+R)), conservative "same bar hits stop and target counts as stop" rule, historical replay of a rule, pinned seed/clock |
| shiyu-coder/Kronos (AAAI 2026) | MIT | NSE in its pretraining (2,554 stocks) | Experiment later, behind an interface | K-line foundation model (4M–102M params, runs on Apple MPS). Pretraining data runs to June 2024, so **any NSE evaluation before July 2024 is contaminated**. Its reported return IC is about 0.06, and its baselines are deep time-series models, not momentum factors. Plug in as an optional `Forecaster` in a separate process; adopt only if it beats momentum, reversal and random-walk baselines walk-forward after costs |

## 3. Largest risks

1. **Data access and licensing.**
   - NSE www pages return 403 to scripts. The `/api` endpoints currently work without cookies but are undocumented.
   - Yahoo is unofficial: intermittent 429s and fundamentals with gaps.
   - Redistribution of exchange data needs an NSE licence.
   - Mitigations: provider adapters, raw-file caching, a cross-check between sources, and a degraded mode.
2. **Point-in-time fundamentals.** Yahoo gives no filing timestamps. Results availability is approximated from
   earnings dates. True point-in-time requires parsing NSE results XBRL with `exchdisstime`.
3. **Corporate actions.** Yahoo does not adjust demergers (seen: VEDL −65% on 2026-04-30, TMPV −40% on
   2025-10-14). These are flagged, not yet corrected.
4. **Company-level exposure data.** NSE industry labels are far too coarse for supply-chain reasoning: HAL and
   Mazagon Dock come out as "railway beneficiaries" through the Capital Goods label. Segment revenue disclosure
   parsing is the key unlock.
5. **No validated edge.** The setup rules are plausible, not proven. Backtesting is the next priority after the
   data foundations.
6. **LLM reliability.** Mitigated with schemas, citation checks, untrusted-content wrapping, no tools, caching
   and versioned prompts.

## 4. Recommendation (adopted)

Build a Python modular monolith on DuckDB:
- **Official NSE files** for the universe, filings and an end-of-day cross-check.
- **Yahoo** as a secondary source for history and statements.
- **In-house deterministic analytics.**
- **Claude CLI** behind a provider interface.
- **Server-rendered web UI.**

Defer heavy frameworks until a measured need appears. The next paid credential worth considering is
**Zerodha Kite Connect (₹500/month)** as an official, ToS-sanctioned OHLCV source. Nothing is needed today.
