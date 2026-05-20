"""Tests for the cfd-research pipeline bundle configuration."""

import json


def test_bundle_file_exists(bundle_path):
    assert bundle_path.exists(), f"Bundle not found at {bundle_path}"


def test_bundle_is_valid_json(bundle_path):
    text = bundle_path.read_text()
    parsed = json.loads(text)
    assert isinstance(parsed, dict)


def test_bundle_has_approval_required_nodes_with_write_report(bundle):
    nodes = bundle["defaults"]["approval_required_nodes"]
    assert "write_report" in nodes


def test_write_report_is_only_gated_node(bundle):
    nodes = bundle["defaults"]["approval_required_nodes"]
    assert nodes == ["write_report"]


def test_bundle_declares_all_dag_nodes(bundle):
    declared = {n["name"] for n in bundle["nodes"]}
    expected = {
        "fetch_fundamentals",
        "fetch_news_sentiment",
        "fetch_technicals",
        "fetch_sector",
        "fetch_yahoo_news",
        "fetch_analyst_actions",
        "fetch_macro_calendar",
        "score_and_decide",
        "write_report",
    }
    assert expected.issubset(declared), f"Missing nodes: {expected - declared}"
