#!/usr/bin/env bash
# dap-run entrypoint (#1094): "run it yourself" with ONE docker command.
#
#   docker run --rm -p 8080:8080 -e ANTHROPIC_API_KEY=... \
#       -v ./bundle.zip:/bundle.zip ghcr.io/lagowski/dap-run:<version>
#
# 1. Finds the pipeline bundle the user mounted (a .zip from the hub, or a
#    *.pipeline-bundle.json), unpacks a zip under /data/.dap-run/bundle.
# 2. Keeps everything local: SQLite under /data, no Postgres, a JWT secret and
#    a login generated on the first start and kept in /data/.dap-run.
# 3. Starts the engine on 127.0.0.1 only (not published) and the dashboard on
#    one port (8080); the dashboard proxies the engine API.
# 4. Imports the bundle once per bundle content and prints the login and the
#    URL of the imported pipeline.
#
# The image calls no server of ours: no telemetry, no update check. The only
# outbound calls are the ones a pipeline makes, with the user's own key.

set -euo pipefail

RUN_DIR="${DAP_DATA_DIR:-/data}/.dap-run"
PUBLIC_PORT="${DAP_RUN_PORT:-8080}"
ENGINE_PORT="${PORT_ENGINE:-7333}"
LOGIN_EMAIL="${DAP_RUN_EMAIL:-you@dap.local}"

log() { printf 'dap-run | %s\n' "$*"; }

mkdir -p "${RUN_DIR}"
chmod 700 "${RUN_DIR}"

# A local run is SQLite only, whatever the host environment exports.
unset DAP_DATABASE_URL

# --- secrets kept across restarts of the same /data volume -------------------
if [[ -z "${DAP_AUTH_JWT_SECRET:-}" ]]; then
    if [[ ! -s "${RUN_DIR}/jwt-secret" ]]; then
        python -c 'import secrets; print(secrets.token_urlsafe(32))' > "${RUN_DIR}/jwt-secret"
        chmod 600 "${RUN_DIR}/jwt-secret"
    fi
    DAP_AUTH_JWT_SECRET="$(cat "${RUN_DIR}/jwt-secret")"
    export DAP_AUTH_JWT_SECRET
fi

if [[ -z "${ANTHROPIC_API_KEY:-}" && -z "${OPENAI_API_KEY:-}" ]]; then
    log "WARNING: neither ANTHROPIC_API_KEY nor OPENAI_API_KEY is set."
    log "         Pipelines that call a model will fail. Restart with -e ANTHROPIC_API_KEY=..."
fi

# --- the bundle ---------------------------------------------------------------
# DAP_RUN_BUNDLE names it; else the first of the documented mount points.
find_bundle() {
    local candidate
    if [[ -n "${DAP_RUN_BUNDLE:-}" ]]; then
        printf '%s' "${DAP_RUN_BUNDLE}"
        return
    fi
    for candidate in /bundle.zip /bundle.json /bundle; do
        if [[ -e "${candidate}" ]]; then
            printf '%s' "${candidate}"
            return
        fi
    done
}

BUNDLE_SRC="$(find_bundle)"
BUNDLE_JSON=""
if [[ -n "${BUNDLE_SRC}" ]]; then
    if [[ ! -e "${BUNDLE_SRC}" ]]; then
        log "ERROR: bundle ${BUNDLE_SRC} does not exist (check the -v path; it must be absolute or ./...)."
        exit 66
    fi
    # Resolves the pipeline-bundle JSON: a zip is unpacked (its python-func
    # packages, if any, become importable), a directory is searched.
    BUNDLE_JSON="$(BUNDLE_SRC="${BUNDLE_SRC}" RUN_DIR="${RUN_DIR}" python - <<'PY'
import os
import shutil
import sys
import zipfile
from pathlib import Path

src = Path(os.environ["BUNDLE_SRC"])
root = src
if src.is_file() and zipfile.is_zipfile(src):
    root = Path(os.environ["RUN_DIR"]) / "bundle"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    with zipfile.ZipFile(src) as archive:
        for member in archive.namelist():
            target = (root / member).resolve()
            if not target.is_relative_to(root.resolve()):
                sys.exit(f"refusing zip entry outside the bundle: {member}")
        archive.extractall(root)
if root.is_file():
    print(root)
    sys.exit(0)
found = sorted(root.rglob("*.pipeline-bundle.json")) or sorted(root.rglob("bundle.json"))
if not found:
    sys.exit(f"no *.pipeline-bundle.json in {src}")
print(found[0])
PY
)"
    BUNDLE_DIR="$(dirname "${BUNDLE_JSON}")"
    export PYTHONPATH="${BUNDLE_DIR}${PYTHONPATH:+:${PYTHONPATH}}"
fi

# --- the local login (the "local token" printed below) -------------------------
if [[ ! -s "${RUN_DIR}/login" ]]; then
    python -c 'import secrets; print(secrets.token_urlsafe(18))' > "${RUN_DIR}/login"
    chmod 600 "${RUN_DIR}/login"
fi
LOGIN_TOKEN="$(cat "${RUN_DIR}/login")"
DB_PATH="${DAP_DB_PATH:-/data/state.db}" LOGIN_EMAIL="${LOGIN_EMAIL}" LOGIN_TOKEN="${LOGIN_TOKEN}" \
    python - <<'PY'
import os
from pathlib import Path

from dap_cli.bootstrap import ensure_admin_user

ensure_admin_user(
    Path(os.environ["DB_PATH"]),
    email=os.environ["LOGIN_EMAIL"],
    password=os.environ["LOGIN_TOKEN"],
)
PY

# --- engine (container-local) + dashboard (the one published port) ------------
DAP_ENGINE_HOST=127.0.0.1 DAP_ENGINE_PORT="${ENGINE_PORT}" python -m dap_engine &
engine_pid=$!

PORT="${PUBLIC_PORT}" \
DAP_ENGINE_URL="http://127.0.0.1:${ENGINE_PORT}" \
HOSTNAME=0.0.0.0 \
    node /opt/dap/dashboard/server.js &
dashboard_pid=$!

trap 'kill -TERM "${engine_pid}" "${dashboard_pid}" 2>/dev/null || true' TERM INT

# --- import the bundle once the engine answers ---------------------------------
if [[ -n "${BUNDLE_JSON}" ]]; then
    ENGINE_URL="http://127.0.0.1:${ENGINE_PORT}" BUNDLE_JSON="${BUNDLE_JSON}" \
    RUN_DIR="${RUN_DIR}" LOGIN_EMAIL="${LOGIN_EMAIL}" LOGIN_TOKEN="${LOGIN_TOKEN}" \
    PUBLIC_PORT="${PUBLIC_PORT}" python - <<'PY' || log "ERROR: bundle import failed (see above); DAP keeps running."
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import httpx

engine = os.environ["ENGINE_URL"]
bundle = Path(os.environ["BUNDLE_JSON"])
marker = Path(os.environ["RUN_DIR"]) / "imported.json"
raw = bundle.read_bytes()
digest = hashlib.sha256(raw).hexdigest()

deadline = time.monotonic() + 120
with httpx.Client(base_url=engine, timeout=30) as client:
    while True:
        try:
            if client.get("/health").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            sys.exit("dap-run | engine did not start within 120 s")
        time.sleep(1)

    previous = json.loads(marker.read_text()) if marker.exists() else {}
    if previous.get("sha256") == digest:
        pipeline_id = previous["pipeline_id"]
        print(f"dap-run | bundle already imported (pipeline {pipeline_id})", flush=True)
    else:
        login = client.post(
            "/auth/jwt/login",
            data={"username": os.environ["LOGIN_EMAIL"], "password": os.environ["LOGIN_TOKEN"]},
        )
        login.raise_for_status()
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = client.post("/pipelines/import", json=json.loads(raw), headers=headers)
        if response.is_error:
            sys.exit(f"dap-run | import refused: HTTP {response.status_code}: {response.text[:500]}")
        pipeline_id = response.json()["id"]
        marker.write_text(json.dumps({"sha256": digest, "pipeline_id": pipeline_id}))
        print(f"dap-run | imported pipeline {pipeline_id} from {bundle.name}", flush=True)

port = os.environ["PUBLIC_PORT"]
print(f"dap-run | open http://localhost:{port}/pipelines/{pipeline_id}", flush=True)
PY
else
    log "no bundle mounted (-v ./bundle.zip:/bundle.zip); DAP starts empty."
fi

log "DAP is running on http://localhost:${PUBLIC_PORT}"
log "log in with  email: ${LOGIN_EMAIL}   password: ${LOGIN_TOKEN}"
log "stop with Ctrl+C (or docker stop); data stays in /data if you mounted it."

wait -n "${engine_pid}" "${dashboard_pid}"
status=$?
kill -TERM "${engine_pid}" "${dashboard_pid}" 2>/dev/null || true
wait "${engine_pid}" "${dashboard_pid}" 2>/dev/null || true
exit ${status}
