"""docs/hosted-dap-design.md (#1095): the level-3 hosted DAP design is complete.

The design is for the owner to decide on, so the test checks that every part the
issue asks for is there and that the cost model carries measured numbers and two
or three priced plans, not that the prose is good.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "hosted-dap-design.md"

REQUIRED_SECTIONS = [
    "## 1. Accounts and tenancy",
    "## 2. Running, queues and quotas",
    "## 3. Connectors",
    "## 4. Provider keys",
    "## 5. Cost model",
    "## 6. Legal and operations",
    "## Owner decision list",
]


def _text() -> str:
    assert DOC.is_file(), f"{DOC.relative_to(ROOT)} is missing"
    return DOC.read_text(encoding="utf-8")


def test_design_has_every_section_in_order() -> None:
    text = _text()
    positions = [text.find(heading) for heading in REQUIRED_SECTIONS]
    missing = [h for h, p in zip(REQUIRED_SECTIONS, positions, strict=True) if p < 0]
    assert not missing, f"missing sections: {missing}"
    assert positions == sorted(positions), "sections are out of order"


def test_tenancy_section_covers_isolation_retention_and_deletion() -> None:
    text = _text().lower()
    for word in ("workspace", "isolation", "secrets", "retention", "deletion"):
        assert word in text, f"tenancy section does not cover {word!r}"


def test_cost_model_is_measured_and_offers_two_or_three_plans() -> None:
    text = _text()
    cost = text[text.index("## 5. Cost model") : text.index("## 6. Legal and operations")]
    assert "Measured" in cost, "cost model has no measured figures"
    assert re.search(r"\d+ runs", cost), "cost model names no measured run count"
    plans = re.findall(r"^\| \*\*(\w+)\*\* \|", cost, flags=re.MULTILINE)
    assert 2 <= len(plans) <= 3, f"want 2-3 price plans in a table, found {plans}"
    assert "margin" in cost.lower()


def test_decision_list_is_last_and_numbered() -> None:
    text = _text()
    tail = text[text.index("## Owner decision list") :]
    assert "\n## " not in tail[3:], "the decision list must be the last section"
    assert len(re.findall(r"^\d+\. ", tail, flags=re.MULTILINE)) >= 5


def test_relative_links_resolve() -> None:
    text = _text()
    for target in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)", text):
        assert (DOC.parent / target).exists(), f"broken link: {target}"
