#!/usr/bin/env bash
# Release smoke test that cleans up after itself through the public API (#1093).
#
# Usage:
#   DAP_ENGINE_URL=http://127.0.0.1:7333 scripts/release-smoke.sh
#   DAP_ENGINE_URL=... DAP_SERVICE_TOKEN=... scripts/release-smoke.sh --sweep [--dry-run]
#
# Default mode: registers a throwaway user (dap-smoke-<ts>-<rand>@example.com),
# logs in, installs the example package (only when DAP_SMOKE_PIP is set),
# imports examples/python-func-pipeline, starts a run and asserts it pauses at
# `gate`. An EXIT trap ALWAYS cleans up: abort the run, DELETE /users/me as the
# throwaway user (removes its agents, pipeline, run and tokens), then uninstall
# the example package. Exit code is non-zero on a failed smoke OR a failed cleanup.
#
# --sweep: POST /admin/smoke-cleanup for every leftover dap-smoke-*@example.com
# user and every orphaned row. Needs a superuser API token in DAP_SERVICE_TOKEN
# (environment only: never an argument, never printed). --dry-run counts only.
#
# Environment:
#   DAP_ENGINE_URL     engine base URL (default http://127.0.0.1:7333)
#   DAP_SMOKE_PIP      optional pip command for the ENGINE's venv, e.g.
#                      "uv pip --python /srv/dap/.venv/bin/python"; when unset the
#                      example package must already be importable by the engine
#   DAP_SMOKE_TIMEOUT  seconds to wait for the run to pause (default 60)
#   DAP_SERVICE_TOKEN  superuser API token, --sweep only
set -euo pipefail

ENGINE="${DAP_ENGINE_URL:-http://127.0.0.1:7333}"
ENGINE="${ENGINE%/}"
TIMEOUT="${DAP_SMOKE_TIMEOUT:-60}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXAMPLE_DIR="$REPO_ROOT/examples/python-func-pipeline"
BUNDLE="$EXAMPLE_DIR/example.pipeline-bundle.json"
PREFIX="dap-smoke-"

MODE=smoke
DRY_RUN=false
for arg in "$@"; do
  case "$arg" in
    --sweep) MODE=sweep ;;
    --dry-run) DRY_RUN=true ;;
    -h | --help)
      sed -n '2,26p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "release-smoke: unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

for tool in curl jq; do
  command -v "$tool" >/dev/null || { echo "release-smoke: $tool is required" >&2; exit 2; }
done

WORK="$(mktemp -d)"
BODY="$WORK/body"

log() { printf 'release-smoke: %s\n' "$*" >&2; }

# api METHOD PATH TOKEN [curl args...] -> prints the HTTP status, body in $BODY.
# The bearer token goes through a header file, so it never appears in argv.
api() {
  local method="$1" path="$2" token="$3"
  shift 3
  local headers="$WORK/headers"
  : >"$headers"
  chmod 600 "$headers"
  if [[ -n "$token" ]]; then
    printf 'Authorization: Bearer %s\n' "$token" >"$headers"
  fi
  curl -sS -o "$BODY" -w '%{http_code}' -X "$method" -H "@$headers" "$@" "$ENGINE$path" ||
    true
}

api_json() {
  local method="$1" path="$2" token="$3" data="$4"
  api "$method" "$path" "$token" -H 'Content-Type: application/json' --data-binary "$data"
}

expect() {
  local got="$1" want="$2" what="$3"
  if [[ "$got" != "$want" ]]; then
    log "FAIL: $what returned HTTP $got (want $want): $(head -c 500 "$BODY")"
    return 1
  fi
}

# ---------------------------------------------------------------- sweep mode
if [[ "$MODE" == sweep ]]; then
  trap 'rm -rf "$WORK"' EXIT
  if [[ -z "${DAP_SERVICE_TOKEN:-}" ]]; then
    log "FAIL: --sweep needs DAP_SERVICE_TOKEN (a superuser API token) in the environment"
    exit 2
  fi
  status=$(api_json POST /admin/smoke-cleanup "$DAP_SERVICE_TOKEN" \
    "$(jq -cn --arg p "$PREFIX" --argjson d "$DRY_RUN" '{email_prefix: $p, dry_run: $d}')")
  expect "$status" 200 "POST /admin/smoke-cleanup" || exit 1
  jq -c . "$BODY"
  log "sweep ok (dry_run=$DRY_RUN)"
  exit 0
fi

# ---------------------------------------------------------------- smoke mode
EMAIL="${PREFIX}$(date -u +%Y%m%d%H%M%S)-$RANDOM$RANDOM@example.com"
PASSWORD="$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')"
JWT=""
RUN_ID=""
INSTALLED=false

cleanup() {
  local smoke_rc=$? failed=0 status
  set +e
  if [[ -n "$RUN_ID" && -n "$JWT" ]]; then
    status=$(api POST "/runs/$RUN_ID/abort" "$JWT")
    # 409 = the run already ended; nothing to abort.
    if [[ "$status" != 200 && "$status" != 409 ]]; then
      log "FAIL: abort of run $RUN_ID returned HTTP $status"
      failed=1
    fi
  fi
  if [[ -n "$JWT" ]]; then
    status=$(api DELETE /users/me "$JWT")
    if [[ "$status" == 204 ]]; then
      log "cleanup: deleted throwaway user $EMAIL"
    else
      log "FAIL: DELETE /users/me returned HTTP $status: $(head -c 300 "$BODY")"
      failed=1
    fi
  fi
  if [[ "$INSTALLED" == true ]]; then
    # shellcheck disable=SC2086 # DAP_SMOKE_PIP is a command line on purpose
    if ! $DAP_SMOKE_PIP uninstall examplepipe >&2; then
      log "FAIL: could not uninstall the example package"
      failed=1
    fi
  fi
  rm -rf "$WORK"
  if [[ $smoke_rc -ne 0 ]]; then
    log "SMOKE FAILED (exit $smoke_rc)"
    exit "$smoke_rc"
  fi
  if [[ $failed -ne 0 ]]; then
    log "CLEANUP FAILED"
    exit 3
  fi
  log "ok: run paused at gate; cleanup done"
}
trap cleanup EXIT

if [[ -n "${DAP_SMOKE_PIP:-}" ]]; then
  # shellcheck disable=SC2086
  $DAP_SMOKE_PIP install -e "$EXAMPLE_DIR" >&2
  INSTALLED=true
fi

log "registering $EMAIL against $ENGINE"
status=$(api_json POST /auth/register "" \
  "$(jq -cn --arg e "$EMAIL" --arg p "$PASSWORD" '{email: $e, password: $p}')")
expect "$status" 201 "POST /auth/register"

# The password goes through a file (no trailing newline), never through argv.
printf '%s' "$PASSWORD" >"$WORK/password"
status=$(api POST /auth/jwt/login "" \
  --data-urlencode "username=$EMAIL" --data-urlencode "password@$WORK/password")
expect "$status" 200 "POST /auth/jwt/login"
JWT="$(jq -r .access_token "$BODY")"

status=$(api POST /pipelines/import "$JWT" -H 'Content-Type: application/json' \
  --data-binary "@$BUNDLE")
expect "$status" 201 "POST /pipelines/import"
PIPELINE_ID="$(jq -r .id "$BODY")"

status=$(api_json POST /runs "$JWT" "$(jq -cn --arg p "$PIPELINE_ID" '{pipeline_id: $p}')")
expect "$status" 201 "POST /runs"
RUN_ID="$(jq -r .id "$BODY")"
log "run $RUN_ID started on pipeline $PIPELINE_ID"

deadline=$((SECONDS + TIMEOUT))
final=""
while ((SECONDS < deadline)); do
  status=$(api GET "/runs/$RUN_ID" "$JWT")
  expect "$status" 200 "GET /runs/$RUN_ID"
  final="$(jq -r .final_status "$BODY")"
  [[ "$final" == running ]] || break
  sleep 1
done
node="$(jq -r '.paused_at_node // ""' "$BODY")"
if [[ "$final" != paused || "$node" != gate ]]; then
  log "FAIL: run ended final_status=$final paused_at_node=$node (want paused at gate)"
  exit 1
fi
log "run $RUN_ID paused at gate"
