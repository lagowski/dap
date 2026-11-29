"""Interaction-log recorder for node executions (#785).

Follow-up to the assistant-path recorder in :mod:`dap_engine.api.assistant`:
same mechanism (:func:`dap_engine.persistence.interaction_log.record_interaction`
+ :func:`dap_engine.redaction.redact`), extended here so the compliance
surface also covers **pipeline node model calls**.

Design:

- Only records for **model-invoking** runtimes (``adapter.kind`` in
  :data:`_MODEL_INVOKING_KINDS`). ``shell`` (bash, python-func) and
  generic ``http`` never call an LLM and are skipped — the exec log
  already covers those.
- Redacts **before** it truncates. Redacting after truncation could
  mid-string a token and defeat the pattern-based rules. Truncation
  caps each side at :data:`DEFAULT_MAX_BYTES_PER_SIDE` bytes (defaults
  to 64 KB); when a side is truncated, ``extra`` carries the original
  byte count so audit users can see how much was dropped.
- Tool calls of an ``agent`` node (``result.structured["tool_calls"]``:
  turn, tool, input, success) go to ``extra["tool_calls"]``, every string
  redacted the same way, then capped at the same per-side byte limit by
  dropping whole trailing entries (``tool_calls_truncated_from_bytes``
  marks a cut) (#813).
- Config flag is read from ``DAP_INTERACTION_LOG_ENABLED`` (mirrors the
  assistant-path :class:`~dap_engine.config.InteractionLogConfig`
  default of ``True``). Env-var-read keeps this module callable from
  the node executor without threading a live :class:`EngineConfig`
  through :class:`~dap_engine.execution.runner.PipelineRunner`.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any

from dap_types import RuntimeResult
from sqlalchemy.orm import Session

from dap_engine.persistence.interaction_log import record_interaction
from dap_engine.redaction import redact

__all__ = [
    "DEFAULT_MAX_BYTES_PER_SIDE",
    "is_enabled",
    "record_node_interaction",
]

# 64 KB per side keeps typical prompts (few KB) and typical responses
# (up to ~30 KB for verbose cortex output) intact while capping the
# per-row storage cost so a runaway response can't fill the log table.
DEFAULT_MAX_BYTES_PER_SIDE = 65536

# Runtime ``kind`` values that indicate an actual LLM call. ``api``
# covers the direct-SDK ``api-call`` adapter; ``cli`` covers the
# subprocess wrappers (``claude-code``, ``codex``, ``aider``,
# ``gemini-cli``) — see ``packages/runtimes/src/dap_runtimes/adapters/``.
_MODEL_INVOKING_KINDS = frozenset({"api", "cli"})


def is_enabled() -> bool:
    """``True`` unless ``DAP_INTERACTION_LOG_ENABLED`` is set to a
    false-like value (``0``, ``false``, ``no``, or the empty string).

    Mirrors :class:`~dap_engine.config.InteractionLogConfig` — enabled
    by default, opt-out via env var.
    """
    raw = os.environ.get("DAP_INTERACTION_LOG_ENABLED")
    if raw is None:
        return True
    return raw.strip().lower() not in {"0", "false", "no", ""}


def record_node_interaction(
    session: Session,
    *,
    run_id: str,
    node_id: str,
    execution_id: str,
    runtime_id: str,
    adapter_kind: str,
    prompt_xml: str,
    result: RuntimeResult,
    known_secrets: Mapping[str, str],
    provider: str | None = None,
    model: str | None = None,
    max_bytes_per_side: int = DEFAULT_MAX_BYTES_PER_SIDE,
) -> None:
    """Append one redacted interaction row for a model-invoking node.

    No-op when the log is disabled (``DAP_INTERACTION_LOG_ENABLED=0``)
    or when the adapter is not model-invoking (``shell``/``http``).

    Caller owns the transaction — this only calls ``session.add`` via
    :func:`record_interaction`, matching the assistant path's contract.
    """
    if not is_enabled():
        return
    if adapter_kind not in _MODEL_INVOKING_KINDS:
        return

    req_text, req_original_bytes = _redact_and_truncate(
        prompt_xml, known_secrets, max_bytes_per_side
    )
    resp_text, resp_original_bytes = _redact_and_truncate(
        result.output, known_secrets, max_bytes_per_side
    )

    extra: dict[str, Any] = {
        "run_id": run_id,
        "node_id": node_id,
        "execution_id": execution_id,
        "runtime_id": runtime_id,
    }
    if req_original_bytes is not None:
        extra["request_truncated_from_bytes"] = req_original_bytes
    if resp_original_bytes is not None:
        extra["response_truncated_from_bytes"] = resp_original_bytes

    raw_calls = (result.structured or {}).get("tool_calls")
    if isinstance(raw_calls, list):
        calls, calls_original_bytes = _redact_and_cap_tool_calls(
            raw_calls, known_secrets, max_bytes_per_side
        )
        extra["tool_calls"] = calls
        if calls_original_bytes is not None:
            extra["tool_calls_truncated_from_bytes"] = calls_original_bytes

    record_interaction(
        session,
        user_id=None,
        surface="node",
        provider=provider,
        model=model,
        redacted_request=[{"role": "user", "content": req_text}],
        redacted_response=resp_text,
        tokens_used=result.tokens_used,
        extra=extra,
    )


def _redact_and_truncate(
    text: str | None,
    known_secrets: Mapping[str, str],
    max_bytes: int,
) -> tuple[str, int | None]:
    """Redact secrets from ``text`` and truncate the redacted result to
    ``max_bytes`` bytes on a UTF-8 codepoint boundary.

    Returns ``(text_out, original_bytes)`` — ``original_bytes`` is
    ``None`` when the redacted text already fit under ``max_bytes``.
    """
    if not text:
        return "", None
    redacted = redact(text, known_secrets=known_secrets)
    encoded = redacted.encode("utf-8")
    if len(encoded) <= max_bytes:
        return redacted, None
    head = _safe_utf8_head(encoded, max_bytes)
    return (
        f"{head}\n[TRUNCATED — original was {len(encoded)} bytes]",
        len(encoded),
    )


def _redact_and_cap_tool_calls(
    calls: list[Any],
    known_secrets: Mapping[str, str],
    max_bytes: int,
) -> tuple[list[Any], int | None]:
    """Redact every string in the agent's ``tool_calls`` entries, then keep
    whole entries, in order, while their JSON form fits in ``max_bytes``.

    Redaction runs first, on the full list, so no cut can leave part of a
    secret behind. Returns ``(kept, original_bytes)``; ``original_bytes``
    (the redacted list's JSON size) is ``None`` when nothing was dropped.
    """
    # The JSON round-trip turns non-JSON values (tuples, objects) into the
    # shapes the JSON column will store, so the size measured is the size kept.
    normalized = json.loads(json.dumps(calls, default=str))
    redacted = [_redact_value(entry, known_secrets) for entry in normalized]
    total = len(json.dumps(redacted).encode("utf-8"))
    if total <= max_bytes:
        return redacted, None
    kept: list[Any] = []
    size = 2  # the enclosing "[]"
    for entry in redacted:
        entry_size = len(json.dumps(entry).encode("utf-8")) + (2 if kept else 0)  # ", "
        if size + entry_size > max_bytes:
            break
        kept.append(entry)
        size += entry_size
    return kept, total


def _redact_value(value: Any, known_secrets: Mapping[str, str]) -> Any:
    """Apply :func:`redact` to every string (keys included) in a JSON value."""
    if isinstance(value, str):
        return redact(value, known_secrets=known_secrets)
    if isinstance(value, list):
        return [_redact_value(item, known_secrets) for item in value]
    if isinstance(value, dict):
        return {
            redact(str(k), known_secrets=known_secrets): _redact_value(v, known_secrets)
            for k, v in value.items()
        }
    return value


def _safe_utf8_head(data: bytes, max_bytes: int) -> str:
    """Largest UTF-8-decodable prefix of ``data`` up to ``max_bytes``.

    A single UTF-8 codepoint is at most 4 bytes, so at most 3 trailing
    bytes need to be peeled off to land on a codepoint boundary.
    """
    head = data[:max_bytes]
    for _ in range(4):
        try:
            return head.decode("utf-8")
        except UnicodeDecodeError:
            head = head[:-1]
    return ""
