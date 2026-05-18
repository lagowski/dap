-- Migration 003: Phase 2 — add workload_type to training_jobs
-- Reviewed and corrected by trading team (2026-05-18).
--
-- Safe to run at any time: existing rows all default to 'training'.
-- CFD inserts MUST wait until queue_manager.py filter is deployed.
--
-- DO NOT add a queue_type CHECK constraint — v5_retrain rows exist in
-- production and would cause the constraint to fail.

ALTER TABLE training_jobs
  ADD COLUMN IF NOT EXISTS workload_type TEXT NOT NULL DEFAULT 'training'
  CHECK (workload_type IN ('training', 'cfd_sweep'));

-- Index for orchestrator pending-job scan (workload-aware)
CREATE INDEX IF NOT EXISTS idx_training_jobs_workload_pending
  ON training_jobs (workload_type, created_at)
  WHERE status = 'pending';
