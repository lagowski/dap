"""write_report pipeline node — markdown generation + DB insert to cfd_research_runs."""

from __future__ import annotations

import json
import os
import uuid
from datetime import date, timezone

import psycopg
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_REPORT_SECTIONS: list[tuple[str, str]] = [
    ("Summary", "summary"),
    ("Score", "score"),
    ("Fundamentals", "fundamentals"),
    ("Technicals", "technicals"),
    ("News", "news"),
    ("Sector", "sector"),
    ("Rationale", "rationale"),
    ("Key Risks", "key_risks"),
    ("Key Catalysts", "key_catalysts"),
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _format_section_body(key: str, data: dict) -> str:
    """Return a human-readable string for a report section."""
    value = data.get(key)
    if key == "summary":
        symbol = data.get("symbol", "N/A")
        decision = data.get("decision", "N/A")
        score = data.get("score", "N/A")
        return (
            f"**Symbol:** {symbol}  \n"
            f"**Decision:** {decision}  \n"
            f"**Composite Score:** {score}  \n"
            f"**Confidence:** {derive_confidence(score) if isinstance(score, (int, float)) else 'N/A'}"
        )
    if key == "score":
        score = data.get("score", "N/A")
        return f"**Composite Score:** {score}"
    if key == "rationale":
        return str(data.get("rationale", "N/A"))
    if key in ("key_risks", "key_catalysts"):
        items = data.get(key, [])
        if isinstance(items, list):
            return "\n".join(f"- {item}" for item in items) or "N/A"
        return str(items)
    # Dict-style sections (fundamentals, technicals, news, sector)
    if isinstance(value, dict):
        lines = [f"- **{k}:** {v}" for k, v in value.items()]
        return "\n".join(lines) or "N/A"
    return str(value) if value is not None else "N/A"


def derive_confidence(score: float) -> str:
    """Map composite score to confidence level.

    - score > 0.75  -> HIGH
    - 0.60 <= score <= 0.75 -> MEDIUM
    - score < 0.60  -> LOW
    """
    if score > 0.75:
        return "HIGH"
    if score >= 0.60:
        return "MEDIUM"
    return "LOW"


def generate_report_md(data: dict) -> str:
    """Build a 9-section markdown research report from upstream node outputs."""
    symbol = data.get("symbol", "Unknown")
    lines: list[str] = [f"# CFD Research Report — {symbol}\n"]

    for title, key in _REPORT_SECTIONS:
        lines.append(f"## {title}\n")
        lines.append(_format_section_body(key, data))
        lines.append("")  # blank line between sections

    return "\n".join(lines)


def insert_research_run(
    *,
    data: dict,
    run_id: str,
    report_md: str,
    confidence: str,
) -> None:
    """INSERT a row into cfd_research_runs with parameterised query."""
    database_url = os.getenv("DATABASE_URL", "")

    # Extract price_at_decision from raw_inputs — already fetched during scoring
    raw = data.get("raw_inputs", {}) or {}
    price_at_decision = (
        (raw.get("fundamentals") or {}).get("price")
        or (raw.get("technicals") or {}).get("current_price")
    )
    if price_at_decision is not None:
        try:
            price_at_decision = float(price_at_decision)
        except (TypeError, ValueError):
            price_at_decision = None

    sql = (
        "INSERT INTO cfd_research_runs "
        "(symbol, run_date, strategy, score, decision, confidence, "
        "fundamentals, news_sentiment, sector_momentum, technicals, risk, "
        "rationale, raw_inputs, report_md, dap_run_id, llm_provider, price_at_decision) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )

    params = (
        data.get("symbol"),
        date.today().isoformat(),
        data.get("strategy"),
        data.get("score"),
        data.get("decision"),
        confidence,
        data.get("fundamentals"),
        data.get("news_sentiment"),
        data.get("sector_momentum"),
        data.get("technicals"),
        data.get("risk"),
        data.get("rationale"),
        __import__("json").dumps({k: v for k, v in raw.items()
                                  if k not in ("rationale",)}, default=str),
        report_md,
        run_id,
        data.get("llm_provider") or None,
        price_at_decision,
    )

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
        conn.commit()


def write_report(data: dict) -> dict:
    """Orchestrate report generation and DB persistence.

    Returns ``{run_id, report_md, decision}``.
    """
    run_id = data.get("dap_run_id") or str(uuid.uuid4())
    score = data.get("score", 0.0)
    confidence = derive_confidence(score)
    report_md = generate_report_md(data)

    insert_research_run(
        data=data,
        run_id=run_id,
        report_md=report_md,
        confidence=confidence,
    )

    return {
        "run_id": run_id,
        "report_md": report_md,
        "decision": data.get("decision"),
    }
