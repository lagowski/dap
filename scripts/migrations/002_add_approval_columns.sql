-- Migration: 002_add_approval_columns
-- Adds human-gate approval columns to cfd_research_runs

ALTER TABLE cfd_research_runs
    ADD COLUMN IF NOT EXISTS approved      BOOLEAN,
    ADD COLUMN IF NOT EXISTS approved_at   TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS approved_by   TEXT;
