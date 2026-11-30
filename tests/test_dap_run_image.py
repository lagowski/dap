"""The ``dap-run`` image (#1094): one docker command runs a pipeline bundle locally.

Two layers:

* Static checks (always run): the Dockerfile, entrypoint, CI workflow and docs
  hold what the issue promises (one port, SQLite, multi-arch publish, the
  Linux / macOS / Windows commands).
* ``test_dap_run_image`` (needs Docker and ``DAP_RUN_IMAGE``): starts the image
  with ``examples/run-it-yourself`` on an ``--internal`` Docker network, so the
  container can reach nothing but a stub Anthropic server on the same network;
  runs the pipeline and asserts its result came from that stub. CI sets
  ``DAP_RUN_REQUIRE=1``, which turns a skip into a failure: a green run that
  skipped the container proves nothing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "docker" / "dap-run" / "Dockerfile"
ENTRYPOINT = ROOT / "docker" / "dap-run" / "entrypoint.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "dap-run-image.yml"
DOCS = ROOT / "docs" / "run-it-yourself.md"
SAMPLE = ROOT / "examples" / "run-it-yourself" / "hello.pipeline-bundle.json"

STUB_SUMMARY = "stub-provider-summary-1094"

# A fake Anthropic Messages API: answers POST /v1/messages and logs each request
# as one JSON line, so the test can assert who called what.
STUB_SERVER = f"""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

REPLY = {{
    "id": "msg_stub", "type": "message", "role": "assistant", "model": "claude-haiku-4-5",
    "content": [{{"type": "text",
                 "text": '<output>{{"implementation_notes": "{STUB_SUMMARY}"}}</output>'}}],
    "stop_reason": "end_turn", "stop_sequence": None,
    "usage": {{"input_tokens": 10, "output_tokens": 5}},
}}

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        # The SDK sends the key as x-api-key or as "Authorization: Bearer <key>".
        bearer = (self.headers.get("authorization") or "").removeprefix("Bearer ")
        print(json.dumps({{"method": "POST", "path": self.path,
                          "api_key": self.headers.get("x-api-key") or bearer or None}}), flush=True)
        ok = self.path.startswith("/v1/messages")
        body = json.dumps(REPLY if ok else {{"error": "unexpected"}}).encode()
        self.send_response(200 if ok else 404)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        print(json.dumps({{"method": "GET", "path": self.path}}), flush=True)
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):
        pass

HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
"""

# Runs inside the dap-run container: logs in with the printed login, triggers a
# run of the imported pipeline, waits for it and prints the run and its state.
DRIVER = """
import json, sys, time
import httpx

pipeline_id, email, password = sys.argv[1:4]
with httpx.Client(base_url="http://127.0.0.1:7333", timeout=30) as c:
    tok = c.post("/auth/jwt/login", data={"username": email, "password": password})
    tok.raise_for_status()
    c.headers["Authorization"] = "Bearer " + tok.json()["access_token"]
    run = c.post("/runs", json={"pipeline_id": pipeline_id,
                                "initial_state": {"description": "DAP runs pipelines."}})
    run.raise_for_status()
    run_id = run.json()["id"]
    deadline = time.monotonic() + 120
    while True:
        run = c.get(f"/runs/{run_id}").json()
        if run["final_status"] in ("success", "failed", "aborted", "paused"):
            break
        if time.monotonic() > deadline:
            break
        time.sleep(1)
    state = c.get(f"/runs/{run_id}/state").json()
    nodes = [{k: n.get(k) for k in ("node_id", "status", "error_message")}
             for n in c.get(f"/runs/{run_id}/nodes").json()]
print(json.dumps({"run": run, "state": state, "nodes": nodes}, default=str))
"""


# --------------------------------------------------------------------------- static


def test_dockerfile_layers_on_the_all_in_one_image_and_publishes_one_port() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "ARG DAP_BASE_IMAGE=" in text
    assert "FROM ${DAP_BASE_IMAGE}" in text
    assert "EXPOSE 8080" in text
    assert "DAP_DB_PATH=/data/state.db" in text
    assert "NEXT_TELEMETRY_DISABLED=1" in text
    assert "dap-run-entrypoint.sh" in text


def test_entrypoint_is_valid_bash_and_keeps_the_run_local() -> None:
    assert os.access(ENTRYPOINT, os.X_OK), "entrypoint.sh must be executable"
    subprocess.run(["bash", "-n", str(ENTRYPOINT)], check=True)
    text = ENTRYPOINT.read_text(encoding="utf-8")
    assert "unset DAP_DATABASE_URL" in text  # SQLite, never a host Postgres
    assert "DAP_ENGINE_HOST=127.0.0.1" in text  # the engine is not published
    assert "/pipelines/import" in text
    assert "/bundle.zip" in text


def test_workflow_builds_both_arches_and_publishes_after_a_release() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow.get(True) or workflow.get("on")  # YAML 1.1 reads `on:` as True
    assert "Release" in triggers["workflow_run"]["workflows"]
    assert "pull_request" in triggers
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "platforms: linux/amd64,linux/arm64" in text
    assert "ghcr.io/${{ github.repository_owner }}/dap-run" in text
    assert "DAP_RUN_REQUIRE" in text
    assert "tests/test_dap_run_image.py" in text


def test_docs_give_the_command_for_linux_macos_and_windows() -> None:
    text = DOCS.read_text(encoding="utf-8")
    for heading in ("Linux", "macOS", "Windows"):
        assert f"### {heading}" in text
    assert text.count("ghcr.io/lagowski/dap-run:") >= 3
    assert "${PWD}" in text  # PowerShell mount syntax
    assert "ANTHROPIC_API_KEY" in text
    assert "OPENAI_API_KEY" in text


def test_sample_bundle_needs_only_the_anthropic_provider() -> None:
    bundle = json.loads(SAMPLE.read_text(encoding="utf-8"))
    agents = bundle["bundled_agents"].values()
    assert {a["runtime_id"] for a in agents} == {"api-call"}
    assert {a["runtime_config"]["provider"] for a in agents} == {"anthropic"}


# --------------------------------------------------------------------------- container


def _docker(
    *args: str, check: bool = True, timeout: float = 120
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], check=check, capture_output=True, text=True, timeout=timeout
    )


@pytest.fixture
def image() -> str:
    name = os.environ.get("DAP_RUN_IMAGE", "")
    required = os.environ.get("DAP_RUN_REQUIRE") == "1"
    reason = ""
    if not name:
        reason = "DAP_RUN_IMAGE is not set"
    elif shutil.which("docker") is None:
        reason = "docker is not on PATH"
    elif _docker("image", "inspect", name, check=False).returncode != 0:
        reason = f"image {name} is not present locally"
    if reason:
        if required:
            pytest.fail(f"DAP_RUN_REQUIRE=1 but {reason}")
        pytest.skip(reason)
    return name


@pytest.fixture
def sandbox(image: str) -> Iterator[dict[str, str]]:
    """An internal network (no route out) holding a stub provider and dap-run."""
    tag = uuid.uuid4().hex[:10]
    names = {"net": f"dap-run-test-{tag}", "stub": f"dap-run-stub-{tag}", "app": f"dap-run-{tag}"}
    _docker("network", "create", "--internal", names["net"])
    try:
        _docker(
            "run", "-d", "--rm", "--name", names["stub"], "--network", names["net"],
            "--network-alias", "provider", "--entrypoint", "python", image, "-c", STUB_SERVER,
        )  # fmt: skip
        _docker(
            "run", "-d", "--name", names["app"], "--network", names["net"],
            "-e", "ANTHROPIC_API_KEY=sk-ant-fake-1094",
            "-e", "ANTHROPIC_BASE_URL=http://provider:8000",
            "-v", f"{SAMPLE}:/bundle.json:ro",
            image,
        )  # fmt: skip
        yield names
    finally:
        for key in ("app", "stub"):
            _docker("rm", "-f", "-v", names[key], check=False)
        _docker("network", "rm", names["net"], check=False)


def _wait_for_log(container: str, needle: str, timeout_s: float = 180) -> str:
    deadline = time.monotonic() + timeout_s
    logs = ""
    while time.monotonic() < deadline:
        result = _docker("logs", container, check=False)
        logs = result.stdout + result.stderr
        if needle in logs:
            return logs
        if (
            _docker("inspect", "-f", "{{.State.Running}}", container, check=False).stdout.strip()
            != "true"
        ):
            break
        time.sleep(2)
    pytest.fail(f"{needle!r} never appeared in the {container} logs:\n{logs[-4000:]}")


def _field(logs: str, prefix: str) -> str:
    for line in logs.splitlines():
        if prefix in line:
            return line.split(prefix, 1)[1].split()[0]
    pytest.fail(f"no {prefix!r} line in the logs:\n{logs[-4000:]}")


def test_dap_run_image(sandbox: dict[str, str]) -> None:
    logs = _wait_for_log(sandbox["app"], "DAP is running on http://localhost:8080")
    assert "imported pipeline" in logs, logs[-4000:]
    pipeline_id = _field(logs, "imported pipeline ")
    email = _field(logs, "email: ")
    password = _field(logs, "password: ")

    # The dashboard answers on the one published port.
    page = _docker(
        "exec", sandbox["app"], "curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
        "http://127.0.0.1:8080/login",
    )  # fmt: skip
    assert page.stdout.strip() == "200", page.stdout

    # The engine is not reachable from the network, only inside the container.
    exposed = _docker(
        "exec", sandbox["stub"], "python", "-c",
        f"import socket; s=socket.socket(); s.settimeout(3); "
        f"print(s.connect_ex(('{sandbox['app']}', 7333)))",
    )  # fmt: skip
    assert exposed.stdout.strip() != "0", "the engine port must not listen on the network"

    driven = _docker(
        "exec", sandbox["app"], "python", "-c", DRIVER, pipeline_id, email, password,
        timeout=180,
    )  # fmt: skip
    result = json.loads(driven.stdout.strip().splitlines()[-1])
    why = {
        "nodes": result["nodes"],
        "failure_reason": result["run"].get("failure_reason"),
        "verification": [
            result["state"].get(k) for k in ("verification_status", "verification_reason")
        ],
    }
    assert result["run"]["final_status"] == "success", json.dumps(why)[:2000]
    assert result["state"]["implementation_notes"] == STUB_SUMMARY

    # Every outbound call went to the configured provider, with the user's key.
    stub_log = _docker("logs", sandbox["stub"]).stdout.splitlines()
    calls = [json.loads(line) for line in stub_log if line.startswith("{")]
    assert calls, "the pipeline never called the provider"
    assert all(c["path"].startswith("/v1/messages") for c in calls), calls
    assert all(c.get("api_key") == "sk-ant-fake-1094" for c in calls), calls

    # The network is internal: nothing beyond it is reachable from the container.
    egress = _docker(
        "exec", sandbox["app"], "curl", "-s", "-m", "5", "-o", "/dev/null", "https://example.com",
        check=False,
    )  # fmt: skip
    assert egress.returncode != 0, "the test network must have no route out"
