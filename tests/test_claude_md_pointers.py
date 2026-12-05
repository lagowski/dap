"""CLAUDE.md lists the everystate skill under ``## Pointers`` (#1107)."""

from __future__ import annotations

from pathlib import Path

CLAUDE_MD = Path(__file__).resolve().parents[1] / "CLAUDE.md"
EXPECTED_LINE = (
    "- Skill added: everystate (2026-12-01): for everystate (DevTools, Orchestration, Science)."
)


def _pointers_section(text: str) -> list[str] | None:
    """Return the lines of the ``## Pointers`` section, or None if it is missing."""
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if line.strip() == "## Pointers":
            section: list[str] = []
            for body_line in lines[start + 1 :]:
                if body_line.startswith("## "):
                    break
                section.append(body_line)
            return section
    return None


def test_pointers_section_exists() -> None:
    assert _pointers_section(CLAUDE_MD.read_text(encoding="utf-8")) is not None


def test_pointers_lists_everystate_skill() -> None:
    section = _pointers_section(CLAUDE_MD.read_text(encoding="utf-8"))
    assert section is not None, "CLAUDE.md has no '## Pointers' section"
    assert EXPECTED_LINE in section
