"""Tests for CFD schema migration (001_cfd_schema.sql) and apply script."""

import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MIGRATION_FILE = REPO_ROOT / "scripts" / "migrations" / "001_cfd_schema.sql"
APPLY_SCRIPT = REPO_ROOT / "scripts" / "apply_migration.sh"


def _read_sql():
    return MIGRATION_FILE.read_text()


def test_migration_file_exists():
    assert MIGRATION_FILE.exists(), f"{MIGRATION_FILE} does not exist"


def test_apply_script_exists_and_executable():
    assert APPLY_SCRIPT.exists(), f"{APPLY_SCRIPT} does not exist"
    assert os.access(APPLY_SCRIPT, os.X_OK), f"{APPLY_SCRIPT} is not executable"


def test_sql_contains_all_four_tables():
    sql = _read_sql().lower()
    for table in ("cfd_symbols", "cfd_research_runs", "cfd_outcomes", "cfd_watchlists"):
        assert f"create table if not exists {table}" in sql, f"Missing CREATE TABLE for {table}"


def test_cfd_symbols_columns():
    sql = _read_sql()
    # Extract cfd_symbols block
    match = re.search(
        r"CREATE TABLE IF NOT EXISTS cfd_symbols\s*\((.*?)\);",
        sql,
        re.IGNORECASE | re.DOTALL,
    )
    assert match, "cfd_symbols CREATE TABLE not found"
    block = match.group(1).lower()
    for col in ("id", "symbol", "description", "exchange", "asset_class", "last_sync"):
        assert col in block, f"Column {col} missing from cfd_symbols"
    assert "timestamptz" in block, "last_sync should be TIMESTAMPTZ"


def test_cfd_research_runs_columns():
    sql = _read_sql()
    match = re.search(
        r"CREATE TABLE IF NOT EXISTS cfd_research_runs\s*\((.*?)\);",
        sql,
        re.IGNORECASE | re.DOTALL,
    )
    assert match, "cfd_research_runs CREATE TABLE not found"
    block = match.group(1).lower()
    columns = [
        "id", "symbol", "run_date", "strategy", "score", "decision",
        "confidence", "fundamentals", "news_sentiment", "sector_momentum",
        "technicals", "risk", "rationale", "raw_inputs", "report_md",
        "dap_run_id", "created_at",
    ]
    for col in columns:
        assert col in block, f"Column {col} missing from cfd_research_runs"
    # Type checks
    float_cols = ("score", "fundamentals", "news_sentiment", "sector_momentum", "technicals", "risk")
    for col in float_cols:
        pattern = rf"{col}\s+float"
        assert re.search(pattern, block), f"{col} should be FLOAT"
    assert "jsonb" in block, "raw_inputs should be JSONB"
    assert "report_md" in block and "text" in block, "report_md should be TEXT"


def test_cfd_outcomes_columns_and_fk():
    sql = _read_sql()
    match = re.search(
        r"CREATE TABLE IF NOT EXISTS cfd_outcomes\s*\((.*?)\);",
        sql,
        re.IGNORECASE | re.DOTALL,
    )
    assert match, "cfd_outcomes CREATE TABLE not found"
    block = match.group(1).lower()
    columns = [
        "id", "research_run_id", "price_at_call", "price_30d", "price_60d",
        "price_90d", "return_30d", "return_60d", "return_90d", "filled_at",
    ]
    for col in columns:
        assert col in block, f"Column {col} missing from cfd_outcomes"
    normalized = block.replace(" ", "").replace("\n", "")
    assert "referencescfd_research_runs(id)" in normalized, \
        "FK reference to cfd_research_runs(id) missing"


def test_cfd_watchlists_columns():
    sql = _read_sql()
    match = re.search(
        r"CREATE TABLE IF NOT EXISTS cfd_watchlists\s*\((.*?)\);",
        sql,
        re.IGNORECASE | re.DOTALL,
    )
    assert match, "cfd_watchlists CREATE TABLE not found"
    block = match.group(1).lower()
    for col in ("id", "name", "symbols", "strategy", "created_at"):
        assert col in block, f"Column {col} missing from cfd_watchlists"
    assert "text[]" in block, "symbols should be TEXT[]"


def test_check_constraint_strategy():
    sql = _read_sql().lower()
    assert "'small-cap'" in sql, "CHECK constraint missing 'small-cap'"
    assert "'large-cap'" in sql, "CHECK constraint missing 'large-cap'"
    assert re.search(r"check\s*\(.*strategy.*in\s*\(", sql, re.DOTALL), \
        "CHECK constraint on strategy not found"


def test_check_constraint_decision():
    sql = _read_sql().lower()
    for val in ("'buy'", "'pass'", "'hold'", "'reduce'"):
        assert val in sql, f"CHECK constraint missing {val}"
    assert re.search(r"check\s*\(.*decision.*in\s*\(", sql, re.DOTALL), \
        "CHECK constraint on decision not found"


def test_check_constraint_confidence():
    sql = _read_sql().lower()
    for val in ("'high'", "'medium'", "'low'"):
        assert val in sql, f"CHECK constraint missing {val}"
    assert re.search(r"check\s*\(.*confidence.*in\s*\(", sql, re.DOTALL), \
        "CHECK constraint on confidence not found"


def test_index_on_symbol_run_date():
    sql = _read_sql().lower()
    assert re.search(r"create index.*on\s+cfd_research_runs\s*\(\s*symbol\s*,\s*run_date\s*\)", sql, re.DOTALL), \
        "Index on cfd_research_runs(symbol, run_date) not found"


def test_index_on_research_run_id():
    sql = _read_sql().lower()
    assert re.search(r"create index.*on\s+cfd_outcomes\s*\(\s*research_run_id\s*\)", sql, re.DOTALL), \
        "Index on cfd_outcomes(research_run_id) not found"


def test_migration_is_idempotent():
    sql = _read_sql().lower()
    # All CREATE TABLE must use IF NOT EXISTS
    tables = re.findall(r"create table\b(.*?)(?=\()", sql)
    for t in tables:
        assert "if not exists" in t, f"CREATE TABLE without IF NOT EXISTS: {t.strip()}"
    # All CREATE INDEX must use IF NOT EXISTS
    indexes = re.findall(r"create index\b(.*?)(?=on\b)", sql)
    for idx in indexes:
        assert "if not exists" in idx, f"CREATE INDEX without IF NOT EXISTS: {idx.strip()}"


def test_apply_script_targets_correct_namespace_and_db():
    content = APPLY_SCRIPT.read_text()
    assert "kubectl exec -n database" in content or "kubectl exec --namespace database" in content, \
        "apply_migration.sh must target namespace 'database'"
    assert "ai_model" in content, "apply_migration.sh must target database 'ai_model'"
    assert "set -euo pipefail" in content, "apply_migration.sh must use set -euo pipefail"
