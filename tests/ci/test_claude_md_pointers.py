"""CLAUDE.md lists the third-party skills added to the repo under `## Pointers`.

Owner rule: a proven third-party tool added to a repo gets one line under `## Pointers`
(`- Skill added: <name> (YYYY-MM-DD): for <purpose>.`). The line must sit inside that
section, not anywhere else in the file, so this reads only the Pointers section.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).parents[2]
CLAUDE_MD = ROOT / "CLAUDE.md"
MUTATION_PROOF_LINE = (
    "- Skill added: mutation-proof (2026-12-01): for mutation-proof (Orchestration)."
)


def _pointers_section() -> list[str] | None:
    """Return the lines after `## Pointers` up to the next `## ` heading, or None."""
    lines = CLAUDE_MD.read_text().splitlines()
    try:
        start = lines.index("## Pointers")
    except ValueError:
        return None
    section: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        section.append(line)
    return section


def test_claude_md_has_pointers_section() -> None:
    assert _pointers_section() is not None, f"{CLAUDE_MD.name} has no '## Pointers' section"


def test_pointers_section_lists_mutation_proof_skill() -> None:
    section = _pointers_section()
    assert section is not None, f"{CLAUDE_MD.name} has no '## Pointers' section"
    assert MUTATION_PROOF_LINE in section, (
        f"'## Pointers' in {CLAUDE_MD.name} lacks the line: {MUTATION_PROOF_LINE}"
    )
