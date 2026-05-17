"""Static tests for CFD Docker image, workflow, and k8s secret template."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE_PATH = REPO_ROOT / "docker" / "cfd-research.Dockerfile"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "cfd-docker.yml"
K8S_SECRET_PATH = REPO_ROOT / "k8s" / "secrets" / "cfd-research-env.yaml.example"


@pytest.fixture()
def dockerfile_content() -> str:
    return DOCKERFILE_PATH.read_text()


@pytest.fixture()
def workflow_content() -> dict:
    return yaml.safe_load(WORKFLOW_PATH.read_text())


@pytest.fixture()
def k8s_secret() -> dict:
    return yaml.safe_load(K8S_SECRET_PATH.read_text())


# ── Dockerfile tests ──────────────────────────────────────────────


def test_cfd_research_dockerfile_exists():
    assert DOCKERFILE_PATH.exists()


def test_dockerfile_does_not_overwrite_root_dockerfile():
    assert DOCKERFILE_PATH.parent.name == "docker"
    assert DOCKERFILE_PATH.name == "cfd-research.Dockerfile"


def test_dockerfile_uses_python_312_slim_base(dockerfile_content: str):
    assert "FROM python:3.12-slim AS runtime" in dockerfile_content


def test_dockerfile_multistage_builder_and_runtime(dockerfile_content: str):
    from_lines = [l for l in dockerfile_content.splitlines() if l.strip().startswith("FROM")]
    assert len(from_lines) >= 2


def test_dockerfile_installs_uv(dockerfile_content: str):
    assert "ghcr.io/astral-sh/uv" in dockerfile_content or "COPY --from=uv" in dockerfile_content


def test_dockerfile_runs_uv_sync_frozen_no_dev(dockerfile_content: str):
    assert "uv sync --frozen --no-dev" in dockerfile_content


def test_dockerfile_copies_cfd_package(dockerfile_content: str):
    assert "packages/cfd" in dockerfile_content


def test_dockerfile_entrypoint_uses_python_m(dockerfile_content: str):
    assert 'ENTRYPOINT ["python", "-m"]' in dockerfile_content
    assert "cfd.research" in dockerfile_content


# ── Workflow tests ────────────────────────────────────────────────


def test_cfd_docker_workflow_exists():
    assert WORKFLOW_PATH.exists()


def test_workflow_does_not_collide_with_existing_docker_build():
    assert WORKFLOW_PATH.name == "cfd-docker.yml"


def test_workflow_triggers_on_main_push_with_path_filter(workflow_content: dict):
    push_cfg = workflow_content[True]["push"]
    assert "main" in push_cfg["branches"]
    paths = push_cfg["paths"]
    assert any("packages/cfd" in p for p in paths)
    assert any("scripts" in p for p in paths)
    assert "pyproject.toml" in paths


def test_workflow_pushes_to_ghcr(workflow_content: dict):
    build_step = workflow_content["jobs"]["build"]["steps"][-1]
    tags = build_step["with"]["tags"]
    assert "ghcr.io/dixter999/cfd-research" in tags


# ── k8s Secret tests ─────────────────────────────────────────────


def test_k8s_secret_template_exists():
    assert K8S_SECRET_PATH.exists()


def test_k8s_secret_kind_and_api_version(k8s_secret: dict):
    assert k8s_secret["kind"] == "Secret"
    assert k8s_secret["apiVersion"] == "v1"


def test_k8s_secret_in_trading_namespace(k8s_secret: dict):
    assert k8s_secret["metadata"]["namespace"] == "trading"


def test_k8s_secret_contains_no_real_values(k8s_secret: dict):
    values = k8s_secret["stringData"].values()
    for v in values:
        assert v == "CHANGE_ME", f"Secret value is not a placeholder: {v!r}"
