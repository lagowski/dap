"""CLAUDE.md records the CI Failure Responder skill under ``## Pointers`` (#1058).

A proven third-party tool added to the repo gets one line under ``## Pointers``
(``- Skill added: <name> (YYYY-MM-DD): for <purpose>.``). This pins that line so
it is not dropped by a later CLAUDE.md rewrite.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_LINE = "- Skill added: CI Failure Responder (cortex pipeline) (2026-11-27)"


def _pointers_section() -> list[str]:
    lines = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
    start = lines.index("## Pointers")
    section: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        section.append(line)
    return section


def test_pointers_section_lists_ci_failure_responder() -> None:
    section = _pointers_section()
    assert any(line.startswith(EXPECTED_LINE) for line in section), (
        f"CLAUDE.md '## Pointers' has no line starting with {EXPECTED_LINE!r}"
    )
