-- CFD Research Pipeline — Patch: add missing columns and indexes
-- Applied on top of 001_cfd_schema.sql.
-- Safe to run multiple times (IF NOT EXISTS guards).
--
-- NOTE: uq_cfd_research_runs_symbol_date was intentionally left as a regular
-- index (not UNIQUE) because the live pipeline allows multiple research runs
-- per symbol per day (re-runs, strategy changes). Enforce uniqueness at the
-- application layer if needed.

-- cfd_symbols: yfinance ticker mapping and display name
ALTER TABLE cfd_symbols ADD COLUMN IF NOT EXISTS yfinance_ticker TEXT;
ALTER TABLE cfd_symbols ADD COLUMN IF NOT EXISTS display_symbol  TEXT;
ALTER TABLE cfd_symbols ADD COLUMN IF NOT EXISTS created_at      TIMESTAMPTZ DEFAULT now();

CREATE INDEX IF NOT EXISTS idx_cfd_symbols_exchange    ON cfd_symbols (exchange);
CREATE INDEX IF NOT EXISTS idx_cfd_symbols_yf_ticker   ON cfd_symbols (yfinance_ticker);

-- cfd_research_runs: human-gate columns + query indexes
ALTER TABLE cfd_research_runs ADD COLUMN IF NOT EXISTS approved    BOOLEAN;
ALTER TABLE cfd_research_runs ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_cfd_research_runs_symbol_date
    ON cfd_research_runs (symbol, run_date);
CREATE INDEX IF NOT EXISTS idx_cfd_research_runs_score
    ON cfd_research_runs (score DESC NULLS LAST);

-- cfd_outcomes: one outcome per run (enforce at application layer)
CREATE UNIQUE INDEX IF NOT EXISTS uq_cfd_outcomes_run
    ON cfd_outcomes (research_run_id);

-- cfd_watchlists: description and updated_at
ALTER TABLE cfd_watchlists ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE cfd_watchlists ADD COLUMN IF NOT EXISTS updated_at  TIMESTAMPTZ DEFAULT now();
