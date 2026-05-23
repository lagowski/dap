#!/usr/bin/env bash
# run_cfd_sweep.sh — CFD sweep script for Contabo machines
# Mirrors the pattern of run_local_training.sh for Orchestrator dispatch.
# Runs qwen2.5:7b locally (no WireGuard to dixter-pc needed).
#
# Usage: ./run_cfd_sweep.sh [watchlist_name] [symbol_slice_start] [symbol_slice_end]
# Examples:
#   ./run_cfd_sweep.sh daily          # full daily watchlist
#   ./run_cfd_sweep.sh daily 0 10     # symbols 0-10 (for parallel slicing)
#
# Environment (set by Orchestrator via SSH):
#   JOB_ID       — tracking ID (from training_jobs.id)
#   MACHINE_NAME — this machine's name (e.g. contabo-02)
#   DATABASE_URL — PostgreSQL connection string
set -euo pipefail

# Self-update: always run the latest version from the repo
git -C "$(dirname "$(realpath "$0")")/.." pull origin main --quiet 2>/dev/null || true

WATCHLIST="${1:-daily}"
SLICE_START="${2:-}"
SLICE_END="${3:-}"

# Parse "daily_0_30" → WATCHLIST=daily SLICE_START=0 SLICE_END=30
if [[ "$WATCHLIST" =~ ^(.+)_([0-9]+)_([0-9]+)$ ]]; then
    WATCHLIST="${BASH_REMATCH[1]}"
    SLICE_START="${BASH_REMATCH[2]}"
    SLICE_END="${BASH_REMATCH[3]}"
fi
# Load trading env (DATABASE_URL + other credentials) if present on this machine
[ -f ~/trading/.env ] && source ~/trading/.env

# Build DATABASE_URL from components if not already a full URL
if [ -z "${DATABASE_URL:-}" ] && [ -n "${AI_MODEL_DB_HOST:-}" ]; then
    DATABASE_URL="postgresql://${AI_MODEL_DB_USER}:${AI_MODEL_DB_PASSWORD}@${AI_MODEL_DB_HOST}:${AI_MODEL_DB_PORT}/${AI_MODEL_DB_NAME}"
fi

JOB_ID="${JOB_ID:-local-$(date +%s)}"
MACHINE_NAME="${MACHINE_NAME:-$(hostname)}"
OLLAMA_URL="http://localhost:11434"
IMAGE="ghcr.io/dixter999/cfd-research:latest"

# Auto-detect capability: GPU → 7b/600s, CPU-only → 3b/120s (fail fast)
if nvidia-smi &>/dev/null; then
    OLLAMA_MODEL="${OLLAMA_MODEL:-qwen2.5:7b}"
    LLM_TIMEOUT_SECONDS="${LLM_TIMEOUT_SECONDS:-600}"
else
    OLLAMA_MODEL="${OLLAMA_MODEL:-qwen2.5:3b}"
    LLM_TIMEOUT_SECONDS="${LLM_TIMEOUT_SECONDS:-120}"
fi

log() { echo "[$(date -u +%H:%M:%S)] [$MACHINE_NAME] $*"; }

log "CFD sweep starting: watchlist=$WATCHLIST job=$JOB_ID"

# Pull latest image (fast if already cached)
log "Pulling latest cfd-research image..."
docker pull "$IMAGE" 2>/dev/null || log "Pull failed — using cached image"

# Warm up model (avoids cold start on first real call)
log "Warming up $OLLAMA_MODEL..."
curl -s "$OLLAMA_URL/api/generate" \
  -d "{\"model\":\"$OLLAMA_MODEL\",\"prompt\":\"hi\",\"stream\":false}" \
  > /dev/null 2>&1 && log "qwen warm" || log "Warm-up failed — continuing anyway"

# Build slice args if this machine is handling a subset
SLICE_ARGS=""
if [ -n "$SLICE_START" ] && [ -n "$SLICE_END" ]; then
  SLICE_ARGS="--slice-start $SLICE_START --slice-end $SLICE_END"
  log "Symbol slice: $SLICE_START to $SLICE_END"
fi

# Run the sweep inside a Docker container
# Label matches KNOWN_PREFIXES in ssh_controller.py so Orchestrator detects it
log "Launching sweep container..."
docker run --rm \
  --name "cfd-sweep-${JOB_ID}" \
  --label "cfd_job_id=${JOB_ID}" \
  --network host \
  -e DATABASE_URL="${DATABASE_URL:-}" \
  -e OLLAMA_URL="$OLLAMA_URL" \
  -e OLLAMA_MODEL="$OLLAMA_MODEL" \
  -e TELEGRAM_BOT_TOKEN="${TELEGRAM_BOT_TOKEN:-}" \
  -e TELEGRAM_CHAT_ID="${TELEGRAM_CHAT_ID:-}" \
  -e FINNHUB_API_KEY="${FINNHUB_API_KEY:-}" \
  -e LLM_TIMEOUT_SECONDS="${LLM_TIMEOUT_SECONDS:-120}" \
  -e MACHINE_NAME="$MACHINE_NAME" \
  "$IMAGE" \
  cfd.sweep --watchlist "$WATCHLIST" ${SLICE_START:+--slice-start $SLICE_START} ${SLICE_END:+--slice-end $SLICE_END}

EXIT_CODE=$?
log "Sweep finished: exit=$EXIT_CODE"

# Write completion back to training_jobs so the Orchestrator knows this machine is free.
# Uses Python+psycopg (available on all Contabos) — psql client is not installed.
# JOB_ID is the integer training_jobs.id when set by the Orchestrator. Falls back to
# local-<timestamp> for manual runs — the WHERE clause simply matches 0 rows.
if [ -n "${JOB_ID:-}" ] && [ -n "${DATABASE_URL:-}" ]; then
  if [ "$EXIT_CODE" -eq 0 ]; then
    python3 - <<EOF 2>/dev/null || true
import psycopg, os
with psycopg.connect(os.environ["DATABASE_URL"]) as c:
    c.execute("UPDATE training_jobs SET status='completed', updated_at=NOW() WHERE id=%s AND workload_type='cfd_sweep'", (int("${JOB_ID}"),))
    c.commit()
EOF
    log "DB writeback: status=completed for job $JOB_ID"
  else
    python3 - <<EOF 2>/dev/null || true
import psycopg, os
with psycopg.connect(os.environ["DATABASE_URL"]) as c:
    c.execute("UPDATE training_jobs SET status='failed', error_message=%s, updated_at=NOW() WHERE id=%s AND workload_type='cfd_sweep'", ("sweep exit code ${EXIT_CODE}", int("${JOB_ID}")))
    c.commit()
EOF
    log "DB writeback: status=failed (exit=$EXIT_CODE) for job $JOB_ID"
  fi
fi

exit $EXIT_CODE
