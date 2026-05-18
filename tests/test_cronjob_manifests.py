"""Tests for Kubernetes CronJob manifests under k8s/cronjobs/."""

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
CRONJOBS_DIR = REPO_ROOT / "k8s" / "cronjobs"

MANIFEST_FILES = [
    "cfd-weekly-sweep.yaml",
    "cfd-daily-watchlist.yaml",
    "cfd-earnings-sweep.yaml",
]


@pytest.fixture(scope="session")
def cronjob_manifests():
    """Load all 3 CronJob manifests once per session."""
    manifests = {}
    for filename in MANIFEST_FILES:
        path = CRONJOBS_DIR / filename
        assert path.exists(), f"{path} does not exist"
        with open(path) as f:
            manifests[filename] = yaml.safe_load(f)
    return manifests


# --- Existence tests ---


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_manifest_exists_and_loadable(filename):
    path = CRONJOBS_DIR / filename
    assert path.exists(), f"{path} does not exist"
    with open(path) as f:
        doc = yaml.safe_load(f)
    assert doc is not None


# --- Schedule tests ---


def test_weekly_sweep_schedule_saturday_0200_utc(cronjob_manifests):
    doc = cronjob_manifests["cfd-weekly-sweep.yaml"]
    assert doc["spec"]["schedule"] == "0 2 * * 6"


def test_daily_watchlist_schedule_weekdays_0600_utc(cronjob_manifests):
    doc = cronjob_manifests["cfd-daily-watchlist.yaml"]
    assert doc["spec"]["schedule"] == "0 6 * * 1-5"


def test_earnings_sweep_schedule_sunday_2000_utc(cronjob_manifests):
    doc = cronjob_manifests["cfd-earnings-sweep.yaml"]
    assert doc["spec"]["schedule"] == "0 20 * * 0"


# --- Common fields (parametrized) ---


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_kind_is_cronjob_api_version_batch_v1(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    assert doc["kind"] == "CronJob"
    assert doc["apiVersion"] == "batch/v1"


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_all_cronjobs_in_trading_namespace(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    assert doc["metadata"]["namespace"] == "trading"


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_concurrency_policy_forbid(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    assert doc["spec"]["concurrencyPolicy"] == "Forbid"


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_restart_policy_on_failure(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    pod_spec = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    assert pod_spec["restartPolicy"] == "OnFailure"


EXPECTED_LIMITS = {
    # Phase 2: daily-watchlist is a 1-row DB insert, not a compute job
    "cfd-daily-watchlist.yaml":    {"memory": "256Mi", "cpu": "100m"},
    "cfd-weekly-sweep.yaml":       {"memory": "1Gi",   "cpu": "500m"},
    "cfd-earnings-sweep.yaml":     {"memory": "1Gi",   "cpu": "500m"},
    "cfd-discover-candidates.yaml":{"memory": "1Gi",   "cpu": "500m"},
    "cfd-enrich-universe.yaml":    {"memory": "1Gi",   "cpu": "500m"},
    "cfd-label-universe.yaml":     {"memory": "1Gi",   "cpu": "500m"},
    "cfd-select-symbols.yaml":     {"memory": "1Gi",   "cpu": "500m"},
}


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_resource_limits(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    container = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    limits = container["resources"]["limits"]
    expected = EXPECTED_LIMITS.get(filename, {"memory": "1Gi", "cpu": "500m"})
    assert limits["memory"] == expected["memory"]
    assert limits["cpu"] == expected["cpu"]


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_image_references_cfd_docker_image(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    container = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    assert container["image"] == "ghcr.io/dixter999/cfd-research:latest"


# --- imagePullSecrets & envFrom (parametrized) ---


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_image_pull_secrets_ghcr_pull_secret(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    pod_spec = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    assert pod_spec["imagePullSecrets"] == [{"name": "ghcr-pull-secret"}]


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_env_from_cfd_research_env_secret(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    container = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    assert {"secretRef": {"name": "cfd-research-env"}} in container["envFrom"]


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_no_inline_env_vars(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    container = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    assert container.get("env") is None


# --- Sweep args (parametrized) ---

EXPECTED_ARGS = {
    "cfd-weekly-sweep.yaml": ["cfd.sweep", "--watchlist", "all-cfd"],
    "cfd-daily-watchlist.yaml": ["python", "scripts/cfd_sweep_phase2_insert.py", "daily"],
    "cfd-earnings-sweep.yaml": ["cfd.sweep", "--watchlist", "earnings-week"],
}


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_sweep_args(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    container = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    assert container["args"] == EXPECTED_ARGS[filename]
