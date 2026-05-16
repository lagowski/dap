#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIGRATION_FILE="${SCRIPT_DIR}/migrations/001_cfd_schema.sql"

if [[ ! -f "$MIGRATION_FILE" ]]; then
    echo "ERROR: Migration file not found: $MIGRATION_FILE"
    exit 1
fi

echo "Applying migration: 001_cfd_schema.sql ..."

kubectl exec -n database postgresql-trading-0 -- psql -U postgres ai_model < "$MIGRATION_FILE"

echo "SUCCESS: Migration 001_cfd_schema applied."
