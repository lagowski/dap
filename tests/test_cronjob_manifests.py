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


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_resource_limits_memory_1gi_cpu_500m(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    container = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    limits = container["resources"]["limits"]
    assert limits["memory"] == "1Gi"
    assert limits["cpu"] == "500m"


@pytest.mark.parametrize("filename", MANIFEST_FILES)
def test_image_references_cfd_docker_image(filename, cronjob_manifests):
    doc = cronjob_manifests[filename]
    container = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    assert container["image"] == "ghcr.io/dixter999/cfd:latest"


# --- Sweep-specific tests ---


def _get_container(doc):
    return doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]


def _get_env_dict(container):
    return {e["name"]: e["value"] for e in container.get("env", [])}


def test_weekly_sweep_targets_all_1578_stocks(cronjob_manifests):
    doc = cronjob_manifests["cfd-weekly-sweep.yaml"]
    container = _get_container(doc)
    env = _get_env_dict(container)
    has_full_mode = "full" in container.get("args", []) or env.get("SWEEP_MODE") == "full"
    assert has_full_mode, "Weekly sweep must reference full mode"


def test_daily_watchlist_references_watchlist_source(cronjob_manifests):
    doc = cronjob_manifests["cfd-daily-watchlist.yaml"]
    container = _get_container(doc)
    env = _get_env_dict(container)
    has_watchlist = "watchlist" in container.get("args", []) or env.get("SWEEP_MODE") == "watchlist"
    assert has_watchlist, "Daily watchlist must reference watchlist mode"


def test_earnings_sweep_references_earnings_window(cronjob_manifests):
    doc = cronjob_manifests["cfd-earnings-sweep.yaml"]
    container = _get_container(doc)
    env = _get_env_dict(container)
    has_earnings = "earnings" in container.get("args", []) or env.get("SWEEP_MODE") == "earnings"
    has_days = env.get("EARNINGS_DAYS") == "7"
    assert has_earnings, "Earnings sweep must reference earnings mode"
    assert has_days, "Earnings sweep must set EARNINGS_DAYS=7"
