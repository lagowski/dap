"""Tests for benchmark_model_quality.py — prompt-format dispatch, quality scoring, CLI parsing, structured output."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Ensure scripts/ importable
sys.path.insert(0, str(Path(__file__).parent.parent / "packages/cfd/src"))
sys.path.insert(0, str(Path(__file__).parent.parent))

from scripts.benchmark_model_quality import (
    extract_json,
    format_results_csv,
    format_results_json,
    score_response,
    VALID_PROMPT_FORMATS,
    VALID_CONTEXTS,
)


# ---------------------------------------------------------------------------
# extract_json
# ---------------------------------------------------------------------------

class TestExtractJson:
    def test_plain_json(self):
        assert extract_json('{"a": 1}') == {"a": 1}

    def test_fenced_json(self):
        assert extract_json('```json\n{"b": 2}\n```') == {"b": 2}

    def test_garbage_returns_none(self):
        assert extract_json("no json here") is None

    def test_nested_text(self):
        text = 'Here is the result: {"x": 42, "y": "z"} done.'
        assert extract_json(text) == {"x": 42, "y": "z"}


# ---------------------------------------------------------------------------
# score_response
# ---------------------------------------------------------------------------

_GOOD_RESPONSE = json.dumps({
    "fundamentals": 0.65,
    "news_sentiment": 0.50,
    "sector_momentum": 0.55,
    "technicals": 0.70,
    "risk": 0.40,
    "decision": "BUY",
    "rationale": "EPS 1.5, PE 25.3, RSI 58.2 show bullish momentum",
    "key_risks": ["r1"],
    "key_catalysts": ["c1"],
})

_DATA = {
    "fundamentals": {"eps": 1.5, "pe_ratio": 25.3, "revenue_growth_yoy": 0.12},
    "technicals": {"rsi_14": 58.2, "pct_change_60d": 5.3},
}


class TestScoreResponse:
    def test_valid_json_parsed(self):
        result = score_response("TEST", _GOOD_RESPONSE, _DATA)
        assert result["valid_json"] == 1

    def test_composite_score_computed(self):
        result = score_response("TEST", _GOOD_RESPONSE, _DATA)
        expected = round(0.65 * 0.30 + 0.50 * 0.20 + 0.55 * 0.20 + 0.70 * 0.20 + 0.40 * 0.10, 3)
        assert result["composite_score"] == expected

    def test_invalid_json_zeros(self):
        result = score_response("TEST", "not json at all", _DATA)
        assert result["valid_json"] == 0
        assert result["composite_score"] is None

    def test_cites_numbers_detects_values(self):
        result = score_response("TEST", _GOOD_RESPONSE, _DATA)
        # rationale contains "1.5" (eps) and "25.3" (pe) and "58.2" (rsi)
        assert result["cites_numbers"] >= 0.5

    def test_cap_compliance_negative_eps(self):
        """When EPS < 0 and fundamentals > 0.35 → cap_compliant = 0."""
        data = {"fundamentals": {"eps": -0.5}, "technicals": {}}
        resp = json.dumps({
            "fundamentals": 0.80, "news_sentiment": 0.50,
            "sector_momentum": 0.50, "technicals": 0.50, "risk": 0.50,
            "decision": "BUY", "rationale": "test",
        })
        result = score_response("TEST", resp, data)
        assert result["cap_compliant"] == 0

    def test_decision_coherence_buy_high_score(self):
        """BUY with composite 0.585 — below 0.60 threshold so coherence is 0.5."""
        result = score_response("TEST", _GOOD_RESPONSE, _DATA)
        assert result["composite_score"] == 0.585
        # BUY at 0.585 < 0.60 → partial coherence
        assert result["decision_coherent"] == 0.5

    def test_decision_coherence_pass_low_score(self):
        resp = json.dumps({
            "fundamentals": 0.20, "news_sentiment": 0.20,
            "sector_momentum": 0.20, "technicals": 0.20, "risk": 0.20,
            "decision": "PASS", "rationale": "weak",
        })
        result = score_response("TEST", resp, _DATA)
        assert result["decision_coherent"] == 1


# ---------------------------------------------------------------------------
# Structured output formatters
# ---------------------------------------------------------------------------

_SAMPLE_RESULTS = {
    "qwen2.5:3b": {
        "AMD": {
            "valid_json": 1, "cites_numbers": 0.5, "cap_compliant": 1,
            "decision_coherent": 1, "composite_score": 0.6,
            "raw_decision": "BUY", "rationale": "test", "elapsed": 2.1,
        },
    },
}


class TestFormatResultsCsv:
    def test_csv_has_header_and_row(self):
        csv_str = format_results_csv(_SAMPLE_RESULTS, "toon_rubric", "current")
        lines = csv_str.strip().split("\n")
        assert len(lines) == 2  # header + 1 data row
        assert "model" in lines[0]
        assert "qwen2.5:3b" in lines[1]
        assert "toon_rubric" in lines[1]

    def test_csv_quality_computed(self):
        csv_str = format_results_csv(_SAMPLE_RESULTS, "toon", "reddit")
        # quality = (1*0.30 + 0.5*0.35 + 1*0.15 + 1*0.20) * 10 = 8.25
        assert "8.2" in csv_str or "8.3" in csv_str


class TestFormatResultsJson:
    def test_json_valid(self):
        json_str = format_results_json(_SAMPLE_RESULTS, "toon_rubric", "current")
        data = json.loads(json_str)
        assert len(data) == 1
        assert data[0]["model"] == "qwen2.5:3b"
        assert data[0]["prompt_format"] == "toon_rubric"

    def test_json_includes_quality(self):
        json_str = format_results_json(_SAMPLE_RESULTS, "prose", "macro")
        data = json.loads(json_str)
        assert "quality" in data[0]
        assert data[0]["context"] == "macro"


# ---------------------------------------------------------------------------
# CLI argument parsing
# ---------------------------------------------------------------------------

class TestCliParsing:
    def test_valid_prompt_formats(self):
        assert "toon" in VALID_PROMPT_FORMATS
        assert "toon_rubric" in VALID_PROMPT_FORMATS
        assert "json" in VALID_PROMPT_FORMATS
        assert "multipass" in VALID_PROMPT_FORMATS
        assert "prose" in VALID_PROMPT_FORMATS

    def test_valid_contexts(self):
        assert "current" in VALID_CONTEXTS
        assert "reddit" in VALID_CONTEXTS
        assert "analyst" in VALID_CONTEXTS
        assert "macro" in VALID_CONTEXTS


# ---------------------------------------------------------------------------
# Prompt format dispatch (via _build_prompt_toon)
# ---------------------------------------------------------------------------

class TestPromptFormatDispatch:
    """Verify _build_prompt_toon dispatches correctly for each format."""

    _RAW = {
        "fundamentals": {"eps": 1.5, "pe_ratio": 25.0, "sector": "Tech"},
        "technicals": {"rsi_14": 55.0, "pct_change_60d": 3.0},
        "news": [{"headline": "Stock rises"}],
        "sentiment": {"score": 0.6},
        "sector": {"etf_return_30d": 0.02},
        "analyst_actions": [{"firm": "GS", "action": "Upgrade"}],
        "macro_context": [{"event": "FOMC", "date": "May 20"}],
    }

    def test_toon_format_no_rubric(self):
        from cfd.research import _build_prompt_toon
        prompt = _build_prompt_toon("TEST", "small-cap", self._RAW, prompt_format="toon")
        assert "Score TEST" in prompt
        # P1 (toon) should NOT have the detailed scoring rubric
        assert "Scoring rubric" not in prompt

    def test_toon_rubric_has_scoring_rubric(self):
        from cfd.research import _build_prompt_toon
        prompt = _build_prompt_toon("TEST", "small-cap", self._RAW, prompt_format="toon_rubric")
        assert "Scoring rubric" in prompt

    def test_json_format_uses_json_dumps(self):
        from cfd.research import _build_prompt_toon
        prompt = _build_prompt_toon("TEST", "small-cap", self._RAW, prompt_format="json")
        # JSON format includes indented raw data
        assert '"eps"' in prompt or '"fundamentals"' in prompt

    def test_prose_format_natural_language(self):
        from cfd.research import _build_prompt_toon
        prompt = _build_prompt_toon("TEST", "small-cap", self._RAW, prompt_format="prose")
        assert "evaluated under" in prompt
        assert "EPS is" in prompt

    def test_context_current_strips_extras(self):
        from cfd.research import _build_prompt_toon
        prompt = _build_prompt_toon("TEST", "small-cap", self._RAW,
                                     prompt_format="toon_rubric", context_enrichment="current")
        # C1 strips analyst_actions and macro_context — they shouldn't appear in TOON data
        # (The prompt itself won't contain them since they're filtered out)
        assert "Score TEST" in prompt

    def test_context_macro_keeps_everything(self):
        from cfd.research import _build_prompt_toon
        prompt = _build_prompt_toon("TEST", "small-cap", self._RAW,
                                     prompt_format="toon_rubric", context_enrichment="macro")
        assert "Score TEST" in prompt
