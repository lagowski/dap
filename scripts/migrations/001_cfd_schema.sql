-- Migration: 001_cfd_schema
-- Creates core CFD research pipeline tables

-- cfd_symbols: instrument catalogue synced from MT5 gateway
CREATE TABLE IF NOT EXISTS cfd_symbols (
    id          SERIAL PRIMARY KEY,
    symbol      TEXT NOT NULL UNIQUE,
    description TEXT,
    exchange    TEXT,
    asset_class TEXT,
    last_sync   TIMESTAMPTZ
);

-- cfd_research_runs: one row per research pipeline execution
CREATE TABLE IF NOT EXISTS cfd_research_runs (
    id               SERIAL PRIMARY KEY,
    symbol           TEXT NOT NULL,
    run_date         DATE NOT NULL,
    strategy         TEXT NOT NULL CHECK (strategy IN ('small-cap', 'large-cap')),
    score            FLOAT,
    decision         TEXT NOT NULL CHECK (decision IN ('BUY', 'PASS', 'HOLD', 'REDUCE')),
    confidence       TEXT NOT NULL CHECK (confidence IN ('HIGH', 'MEDIUM', 'LOW')),
    fundamentals     FLOAT,
    news_sentiment   FLOAT,
    sector_momentum  FLOAT,
    technicals       FLOAT,
    risk             FLOAT,
    rationale        TEXT,
    raw_inputs       JSONB,
    report_md        TEXT,
    dap_run_id       TEXT,
    created_at       TIMESTAMPTZ DEFAULT now()
);

-- cfd_outcomes: tracks price performance after a research call
CREATE TABLE IF NOT EXISTS cfd_outcomes (
    id               SERIAL PRIMARY KEY,
    research_run_id  INTEGER NOT NULL REFERENCES cfd_research_runs(id),
    price_at_call    FLOAT,
    price_30d        FLOAT,
    price_60d        FLOAT,
    price_90d        FLOAT,
    return_30d       FLOAT,
    return_60d       FLOAT,
    return_90d       FLOAT,
    filled_at        TIMESTAMPTZ
);

-- cfd_watchlists: named symbol groups for batch processing
CREATE TABLE IF NOT EXISTS cfd_watchlists (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL,
    symbols    TEXT[],
    strategy   TEXT NOT NULL CHECK (strategy IN ('small-cap', 'large-cap')),
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_cfd_research_runs_symbol_run_date
    ON cfd_research_runs (symbol, run_date);

CREATE INDEX IF NOT EXISTS idx_cfd_outcomes_research_run_id
    ON cfd_outcomes (research_run_id);
