#!/usr/bin/env bash
# Apply a CFD migration to PostgreSQL at 10.0.0.5 via kubectl exec.
# Usage: ./scripts/apply_migration.sh scripts/migrations/001_cfd_schema.sql
set -euo pipefail

MIGRATION_FILE="${1:-}"
if [ -z "$MIGRATION_FILE" ]; then
    echo "Usage: $0 <migration_file.sql>"
    exit 1
fi
[ -f "$MIGRATION_FILE" ] || { echo "ERROR: file not found: $MIGRATION_FILE"; exit 1; }

KUBECONFIG=/home/rla/.kube/config
export KUBECONFIG

POD=$(kubectl get pods -n database --no-headers 2>/dev/null \
    | grep "postgresql-trading" | awk '{print $1}' | head -1)
[ -n "$POD" ] || { echo "ERROR: no postgresql-trading pod found"; exit 1; }

echo "Applying $(basename "$MIGRATION_FILE") → pod $POD (ai_model DB)..."
kubectl exec -n database "$POD" -- \
    psql -U ai_model -d ai_model -v ON_ERROR_STOP=1 \
    < "$MIGRATION_FILE"
echo "Done."
