-- MINT storage schema (DuckDB). Idempotent: every statement must be safe to re-run.
-- Conventions:
--   * instrument_id = '<EXCHANGE>:<SYMBOL>' (e.g. 'NSE:RELIANCE')
--   * every fact row carries source, retrieved_at and origin ('live' | 'fixture')
--   * available_at = when the fact became public (point-in-time); NULL when unknown -> not backtest-safe

CREATE TABLE IF NOT EXISTS schema_meta (key VARCHAR PRIMARY KEY, value VARCHAR);

CREATE TABLE IF NOT EXISTS instruments (
    instrument_id     VARCHAR PRIMARY KEY,
    exchange          VARCHAR NOT NULL,
    symbol            VARCHAR NOT NULL,
    name              VARCHAR NOT NULL,
    isin              VARCHAR,
    industry          VARCHAR,
    asset_class       VARCHAR NOT NULL DEFAULT 'equity',
    currency          VARCHAR NOT NULL DEFAULT 'INR',
    provider_symbols  JSON,
    source            VARCHAR NOT NULL,
    retrieved_at      TIMESTAMPTZ NOT NULL,
    origin            VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS index_membership (
    index_name     VARCHAR NOT NULL,
    instrument_id  VARCHAR NOT NULL,
    source         VARCHAR NOT NULL,
    retrieved_at   TIMESTAMPTZ NOT NULL,
    origin         VARCHAR NOT NULL,
    PRIMARY KEY (index_name, instrument_id)
);

-- Constituent snapshots, one per ingest day: the start of survivorship-safe membership history.
CREATE TABLE IF NOT EXISTS index_membership_history (
    snapshot_date  DATE NOT NULL,
    index_name     VARCHAR NOT NULL,
    instrument_id  VARCHAR NOT NULL,
    source         VARCHAR NOT NULL,
    PRIMARY KEY (snapshot_date, index_name, instrument_id)
);

-- Daily bars. `adjustment` documents the price basis; Yahoo 'Close' is split-adjusted (not dividend-adjusted).
CREATE TABLE IF NOT EXISTS price_bars (
    instrument_id  VARCHAR NOT NULL,
    date           DATE NOT NULL,
    open           DOUBLE,
    high           DOUBLE,
    low            DOUBLE,
    close          DOUBLE,
    adj_close      DOUBLE,
    volume         DOUBLE,
    adjustment     VARCHAR NOT NULL,
    source         VARCHAR NOT NULL,
    retrieved_at   TIMESTAMPTZ NOT NULL,
    origin         VARCHAR NOT NULL,
    PRIMARY KEY (instrument_id, date, source)
);

CREATE TABLE IF NOT EXISTS corporate_actions (
    instrument_id  VARCHAR NOT NULL,
    ex_date        DATE NOT NULL,
    action_type    VARCHAR NOT NULL,   -- 'split' (value = ratio new/old shares) | 'dividend' (value = INR/share)
    value          DOUBLE NOT NULL,
    source         VARCHAR NOT NULL,
    retrieved_at   TIMESTAMPTZ NOT NULL,
    origin         VARCHAR NOT NULL,
    PRIMARY KEY (instrument_id, ex_date, action_type, source)
);

-- Long-format financial statement lines, canonical metric names (see data/normalize.py).
CREATE TABLE IF NOT EXISTS financials (
    instrument_id        VARCHAR NOT NULL,
    period_end           DATE NOT NULL,
    period_type          VARCHAR NOT NULL,   -- 'Q' quarterly | 'A' annual (fiscal year)
    statement            VARCHAR NOT NULL,   -- 'income' | 'balance' | 'cashflow'
    metric               VARCHAR NOT NULL,
    value                DOUBLE,
    currency             VARCHAR NOT NULL,
    basis                VARCHAR NOT NULL,   -- 'consolidated' | 'standalone' | 'unknown'
    source               VARCHAR NOT NULL,
    source_field         VARCHAR,            -- provider's original line-item label
    retrieved_at         TIMESTAMPTZ NOT NULL,
    available_at         TIMESTAMPTZ,
    available_at_method  VARCHAR,            -- e.g. 'earnings_date_match' | NULL
    origin               VARCHAR NOT NULL,
    PRIMARY KEY (instrument_id, period_end, period_type, metric, source)
);

CREATE TABLE IF NOT EXISTS earnings_events (
    instrument_id  VARCHAR NOT NULL,
    event_time     TIMESTAMPTZ NOT NULL,
    eps_estimate   DOUBLE,
    eps_reported   DOUBLE,
    surprise_pct   DOUBLE,
    source         VARCHAR NOT NULL,
    retrieved_at   TIMESTAMPTZ NOT NULL,
    origin         VARCHAR NOT NULL,
    PRIMARY KEY (instrument_id, event_time, source)
);

-- Exchange disclosures. disseminated_at is the exchange dissemination time (the point-in-time key).
CREATE TABLE IF NOT EXISTS announcements (
    ann_id           VARCHAR PRIMARY KEY,   -- '<source>:<source id>'; dedup key
    instrument_id    VARCHAR,
    symbol           VARCHAR,
    isin             VARCHAR,
    company          VARCHAR,
    subject          VARCHAR,
    body             VARCHAR,
    category         VARCHAR,               -- rule-based classification (data/normalize.py)
    materiality      VARCHAR,               -- high | medium | low | routine
    disseminated_at  TIMESTAMPTZ,
    attachment_url   VARCHAR,
    has_xbrl         BOOLEAN,
    industry         VARCHAR,
    source           VARCHAR NOT NULL,
    retrieved_at     TIMESTAMPTZ NOT NULL,
    origin           VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS market_snapshots (
    instrument_id       VARCHAR NOT NULL,
    as_of               TIMESTAMPTZ NOT NULL,
    last_price          DOUBLE,
    shares_outstanding  DOUBLE,
    market_cap          DOUBLE,
    currency            VARCHAR,
    source              VARCHAR NOT NULL,
    retrieved_at        TIMESTAMPTZ NOT NULL,
    origin              VARCHAR NOT NULL,
    PRIMARY KEY (instrument_id, as_of, source)
);

CREATE TABLE IF NOT EXISTS ingest_runs (
    run_id        VARCHAR PRIMARY KEY,
    job           VARCHAR NOT NULL,
    provider      VARCHAR NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL,
    finished_at   TIMESTAMPTZ,
    status        VARCHAR NOT NULL,     -- running | ok | partial | failed
    items_ok      INTEGER DEFAULT 0,
    items_failed  INTEGER DEFAULT 0,
    message       VARCHAR
);

CREATE TABLE IF NOT EXISTS data_issues (
    run_id         VARCHAR,
    instrument_id  VARCHAR,
    severity       VARCHAR NOT NULL,    -- info | warning | error
    check_name     VARCHAR NOT NULL,
    detail         VARCHAR NOT NULL,
    detected_at    TIMESTAMPTZ NOT NULL
);

-- Relationship graph. Entities are companies, industries, products, commodities, programmes, ...
CREATE TABLE IF NOT EXISTS entities (
    entity_id    VARCHAR PRIMARY KEY,   -- '<type>:<slug>' or an instrument_id for listed companies
    entity_type  VARCHAR NOT NULL,
    name         VARCHAR NOT NULL,
    attrs        JSON,
    created_at   TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS relationships (
    rel_id            VARCHAR PRIMARY KEY,
    src_id            VARCHAR NOT NULL,
    dst_id            VARCHAR NOT NULL,
    rel_type          VARCHAR NOT NULL,   -- member_of_industry | supplies | customer_of | input_to | benefits_from | ...
    impact_direction  VARCHAR,            -- positive | negative | mixed | unknown (effect of src change on dst)
    status            VARCHAR NOT NULL,   -- verified | hypothesis | speculative
    confidence        DOUBLE,             -- 0-1
    importance        DOUBLE,             -- 0-1, share of dst business plausibly affected
    horizon           VARCHAR,
    segment           VARCHAR,
    conditions        VARCHAR,            -- when the relationship may not hold
    evidence          JSON,               -- [{source, ref, summary, retrieved_at}]
    created_by        VARCHAR NOT NULL,   -- rule:<name> | ai:<provider>/<model>/<prompt_version> | human
    created_at        TIMESTAMPTZ NOT NULL,
    updated_at        TIMESTAMPTZ NOT NULL
);

-- Results of each analysis run per instrument, kept so "why was this flagged" is answerable later.
CREATE TABLE IF NOT EXISTS analysis_snapshots (
    instrument_id  VARCHAR NOT NULL,
    as_of          DATE NOT NULL,
    computed_at    TIMESTAMPTZ NOT NULL,
    status         VARCHAR,
    score          DOUBLE,
    payload        JSON NOT NULL,
    PRIMARY KEY (instrument_id, as_of, computed_at)
);

CREATE TABLE IF NOT EXISTS ai_calls (
    call_id         VARCHAR PRIMARY KEY,
    task            VARCHAR NOT NULL,
    prompt_version  VARCHAR NOT NULL,
    provider        VARCHAR NOT NULL,
    model           VARCHAR,
    input_hash      VARCHAR NOT NULL,
    started_at      TIMESTAMPTZ NOT NULL,
    duration_ms     INTEGER,
    status          VARCHAR NOT NULL,   -- ok | error | invalid_output | cached
    cost_usd        DOUBLE,
    error           VARCHAR,
    output          JSON
);

-- Backtests: one row per run (params, data fingerprint, summary) and one per simulated trade.
CREATE TABLE IF NOT EXISTS backtest_runs (
    run_id        VARCHAR PRIMARY KEY,
    created_at    TIMESTAMPTZ NOT NULL,
    code_version  VARCHAR,
    params        JSON NOT NULL,
    fingerprint   JSON NOT NULL,
    summary       JSON NOT NULL
);

CREATE TABLE IF NOT EXISTS backtest_trades (
    run_id          VARCHAR NOT NULL,
    trade_id        VARCHAR NOT NULL,
    parent          VARCHAR,            -- signal trade a baseline control was matched to
    instrument_id   VARCHAR NOT NULL,
    setup           VARCHAR NOT NULL,
    stream          VARCHAR NOT NULL,   -- qualifying | all
    variant         VARCHAR NOT NULL,   -- signal | random_same_date | uptrend_same_date
    qualifying      BOOLEAN,
    split           VARCHAR,            -- train | validation | test
    signal_date     DATE,
    entry_date      DATE,
    entry           DOUBLE,
    stop            DOUBLE,
    target          DOUBLE,
    target_method   VARCHAR,
    planned_rr_net  DOUBLE,
    exit_date       DATE,
    exit_price      DOUBLE,
    exit_reason     VARCHAR,
    bars_held       INTEGER,
    r_net           DOUBLE,
    ret_net_pct     DOUBLE,
    discontinuity   BOOLEAN,
    PRIMARY KEY (run_id, trade_id)
);

-- Pre-registered hypothesis tests (docs/hypotheses.md): one row per run, full results in payload.
CREATE TABLE IF NOT EXISTS hypothesis_runs (
    run_id           VARCHAR PRIMARY KEY,
    created_at       TIMESTAMPTZ NOT NULL,
    code_version     VARCHAR,
    registry_commit  VARCHAR,
    payload          JSON NOT NULL
);

-- Exchange results filings (NSE XBRL). disseminated_at is the exchange dissemination time: the point-in-time key.
CREATE TABLE IF NOT EXISTS filings (
    filing_id        VARCHAR PRIMARY KEY,
    instrument_id    VARCHAR NOT NULL,
    source           VARCHAR NOT NULL,      -- nse_results | nse_integrated
    period_start     DATE,
    period_end       DATE NOT NULL,
    basis            VARCHAR,               -- consolidated | standalone (as declared in the XBRL when available)
    audited          VARCHAR,
    disseminated_at  TIMESTAMPTZ NOT NULL,
    xbrl_url         VARCHAR,
    status           VARCHAR NOT NULL,      -- parsed | failed
    parser_version   VARCHAR,
    warnings         VARCHAR,
    retrieved_at     TIMESTAMPTZ NOT NULL,
    origin           VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS filed_financials (
    filing_id        VARCHAR NOT NULL,
    instrument_id    VARCHAR NOT NULL,
    period_end       DATE NOT NULL,
    period_kind      VARCHAR NOT NULL,      -- Q (the quarter) | YTD (fiscal year to date)
    basis            VARCHAR,
    metric           VARCHAR NOT NULL,
    value            DOUBLE NOT NULL,
    disseminated_at  TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (filing_id, period_kind, metric)
);

CREATE TABLE IF NOT EXISTS filed_segments (
    filing_id        VARCHAR NOT NULL,
    instrument_id    VARCHAR NOT NULL,
    period_end       DATE NOT NULL,
    basis            VARCHAR,
    segment          VARCHAR NOT NULL,
    revenue          DOUBLE,
    result           DOUBLE,
    disseminated_at  TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (filing_id, segment)
);

-- Portfolio simulations (docs/hypotheses.md, iteration 6): one row per run, full results in payload.
CREATE TABLE IF NOT EXISTS portfolio_runs (
    run_id           VARCHAR PRIMARY KEY,
    created_at       TIMESTAMPTZ NOT NULL,
    registry_commit  VARCHAR,
    payload          JSON NOT NULL
);

-- Full-market NSE end-of-day history (series EQ), unadjusted official prices (iteration 7).
CREATE TABLE IF NOT EXISTS market_eod (
    date          DATE NOT NULL,
    symbol        VARCHAR NOT NULL,
    isin          VARCHAR,
    open          DOUBLE,
    high          DOUBLE,
    low           DOUBLE,
    close         DOUBLE,
    prev_close    DOUBLE,
    volume        DOUBLE,
    traded_value  DOUBLE,
    trades        DOUBLE,
    PRIMARY KEY (date, symbol)
);

CREATE TABLE IF NOT EXISTS market_eod_sessions (
    date          DATE PRIMARY KEY,
    source_url    VARCHAR NOT NULL,
    rows          INTEGER NOT NULL,
    retrieved_at  TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS nse_corporate_actions (
    symbol    VARCHAR NOT NULL,
    isin      VARCHAR,
    ex_date   DATE NOT NULL,
    subject   VARCHAR NOT NULL,
    kind      VARCHAR,
    factor    DOUBLE,
    PRIMARY KEY (symbol, ex_date, subject)
);

CREATE TABLE IF NOT EXISTS symbol_changes (
    old_symbol   VARCHAR NOT NULL,
    new_symbol   VARCHAR NOT NULL,
    change_date  DATE NOT NULL,
    PRIMARY KEY (old_symbol, new_symbol, change_date)
);

-- Survivorship-safe re-tests (docs/hypotheses.md, iteration 7): one row per run.
CREATE TABLE IF NOT EXISTS pit_runs (
    run_id           VARCHAR PRIMARY KEY,
    created_at       TIMESTAMPTZ NOT NULL,
    registry_commit  VARCHAR,
    payload          JSON NOT NULL
);

-- Forward paper tracking (hypothetical; no orders): members frozen at each decision date.
CREATE TABLE IF NOT EXISTS paper_decisions (
    decision_date  DATE NOT NULL,
    portfolio      VARCHAR NOT NULL,
    instrument_id  VARCHAR NOT NULL,
    recorded_at    TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (decision_date, portfolio, instrument_id)
);

-- Securities master: every NSE-listed equity (EQUITY_L.csv), not just the research universe. Feeds news tagging.
CREATE TABLE IF NOT EXISTS securities (
    symbol        VARCHAR PRIMARY KEY,
    name          VARCHAR NOT NULL,
    series        VARCHAR,
    isin          VARCHAR,
    listing_date  DATE,
    face_value    DOUBLE,
    source        VARCHAR NOT NULL,
    retrieved_at  TIMESTAMPTZ NOT NULL,
    origin        VARCHAR NOT NULL
);
