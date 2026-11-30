"""Prompt → pipeline bundle, via an operator-configured generator (cortex#1774 S5).

The engine does not design pipelines itself. An operator opts in by setting
``DAP_PIPELINE_GENERATOR_COMMAND`` (``ServerConfig.pipeline_generator_command``)
to a command such as ``cortex pipeline new --json --out <dir>``. The contract:

* the engine appends the user's prompt as the LAST argv element (never a shell);
* exit 0 → stdout is ONE JSON object with a ``bundle`` key holding a
  ``pipeline-export/1|2`` envelope (optional ``name`` / ``nodes``);
* exit 2 → the generator refused (bad prompt, invalid design); stderr says why;
* anything else is a generator failure.

The endpoint only returns the bundle; importing it into the canvas is the
existing ``POST /pipelines/import``, so every import rule (DAG validation,
``min_dap_version``, bundled agents) still applies to generated pipelines.
"""

from __future__ import annotations

import importlib
import json
import logging
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dap_engine.api.schemas import PipelineImportRequest

logger = logging.getLogger("dap.engine.pipeline_generator")

PROMPT_MAX_CHARS = 4000
_STDERR_TAIL_CHARS = 2000
# Generator exit code meaning "refused" (cortex: bad prompt / invalid design).
EXIT_REFUSED = 2


class GeneratePipelineRequest(BaseModel):
    """Body of ``POST /pipelines/generate``."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        min_length=1,
        max_length=PROMPT_MAX_CHARS,
        description="What the pipeline should do, in plain words.",
    )


class GeneratedPipeline(BaseModel):
    """Response of ``POST /pipelines/generate``: a bundle ready for ``/pipelines/import``."""

    name: str
    nodes: int
    bundle: dict[str, Any] = Field(
        description="pipeline-export envelope; POST it to /pipelines/import as-is."
    )
    package_dir: str | None = Field(
        default=None,
        description=(
            "Where the generator wrote the package on disk (its JSON ``package_dir``). "
            "A public front-end passes it back on import as ``X-DAP-Package-Dir`` so "
            "the daily cleanup can remove it when the visitor pipeline expires."
        ),
    )


class PipelineGeneratorStatus(BaseModel):
    """Response of ``GET /pipelines/generate``: is the prompt box usable here."""

    enabled: bool


class PipelineGeneratorError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _tail(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= _STDERR_TAIL_CHARS else "…" + text[-_STDERR_TAIL_CHARS:]


def run_generator(command: list[str] | None, prompt: str, timeout_s: float) -> GeneratedPipeline:
    """Run the generator and return its validated bundle; raise with an HTTP status."""
    if not command:
        raise PipelineGeneratorError(
            503,
            "pipeline generator not configured on this engine (set DAP_PIPELINE_GENERATOR_COMMAND)",
        )
    prompt = prompt.strip()
    if not prompt:
        raise PipelineGeneratorError(422, "prompt is empty")
    try:
        proc = subprocess.run(  # argv list, no shell; command is operator config
            [*command, prompt],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PipelineGeneratorError(504, f"generator timed out after {timeout_s:g}s") from exc
    except OSError as exc:
        raise PipelineGeneratorError(502, f"generator could not start: {exc}") from exc

    if proc.returncode == EXIT_REFUSED:
        raise PipelineGeneratorError(422, f"generator refused: {_tail(proc.stderr)}")
    if proc.returncode != 0:
        raise PipelineGeneratorError(
            502, f"generator failed (exit {proc.returncode}): {_tail(proc.stderr)}"
        )
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise PipelineGeneratorError(502, f"generator stdout is not JSON: {exc}") from exc
    if not isinstance(out, dict) or not isinstance(out.get("bundle"), dict):
        raise PipelineGeneratorError(502, "generator stdout has no 'bundle' object")
    bundle = out["bundle"]
    try:
        parsed = PipelineImportRequest.model_validate(bundle)
    except ValidationError as exc:
        raise PipelineGeneratorError(
            502, f"generator returned an invalid bundle: {exc.error_count()} error(s): {exc}"
        ) from exc
    name = str(out.get("name") or parsed.pipeline.name)
    nodes = out.get("nodes")
    if not isinstance(nodes, int):
        nodes = len(parsed.pipeline.nodes)
    package_dir = out.get("package_dir")
    if not isinstance(package_dir, str) or not package_dir.strip():
        package_dir = None
    logger.info("generated pipeline %r (%d nodes)", name, nodes)
    return GeneratedPipeline(name=name, nodes=nodes, bundle=bundle, package_dir=package_dir)


def generator_out_dir(command: list[str] | None) -> Path | None:
    """The generator's ``--out <dir>`` (or ``--out=<dir>``), resolved; ``None`` if absent.

    The daily cleanup of expired visitor pipelines deletes a package dir only
    when it is inside this directory (#1096).
    """
    if not command:
        return None
    for i, arg in enumerate(command):
        value: str | None = None
        if arg == "--out" and i + 1 < len(command):
            value = command[i + 1]
        elif arg.startswith("--out="):
            value = arg.split("=", 1)[1]
        if value:
            return Path(value).expanduser().resolve()
    return None


# ---------------------------------------------------------------------------
# Prompt-box helpers: viability check, rules popup, example chips (#1083).
#
# The logic lives outside DAP (cortex: ``cortex.pipelines.box:check`` /
# ``:rules`` / ``:examples``). The operator names each callable in the
# ``module:function`` form python-func nodes already use; the engine imports
# it lazily, once, and returns its result verbatim.
# ---------------------------------------------------------------------------

BOX_CALL_TIMEOUT_SECONDS = 3.0
BOX_LIST_CACHE_SECONDS = 600.0
EXAMPLES_MAX = 25

# Shared pool so a hung callable cannot hold a request past its timeout. A
# timed-out call keeps its worker thread until it returns; the pool bounds that.
_BOX_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="dap-prompt-box")


class GenerateCheckRequest(BaseModel):
    """Body of ``POST /pipelines/generate/check``."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        min_length=1,
        max_length=PROMPT_MAX_CHARS,
        description="The prompt the box is about to generate from.",
    )


def _import_callable(ref: str) -> Callable[..., Any]:
    module_path, sep, attr = ref.partition(":")
    if not sep or not module_path or not attr:
        raise PipelineGeneratorError(
            502, f"invalid callable reference {ref!r} (want module:function)"
        )
    try:
        fn = getattr(importlib.import_module(module_path), attr)
    except Exception as exc:
        raise PipelineGeneratorError(
            502, f"could not import {ref!r}: {type(exc).__name__}: {exc}"
        ) from exc
    if not callable(fn):
        raise PipelineGeneratorError(502, f"{ref!r} is not callable")
    return cast("Callable[..., Any]", fn)


class PromptBox:
    """Resolves and calls the operator's box callables; one instance per app."""

    def __init__(
        self,
        *,
        check: str | None,
        rules: str | None,
        examples: str | None,
        timeout_s: float = BOX_CALL_TIMEOUT_SECONDS,
        cache_s: float = BOX_LIST_CACHE_SECONDS,
    ) -> None:
        self._refs = {"check": check, "rules": rules, "examples": examples}
        self._timeout_s = timeout_s
        self._cache_s = cache_s
        self._fns: dict[str, Callable[..., Any]] = {}
        self._cache: dict[tuple[Any, ...], tuple[float, list[Any]]] = {}
        self._lock = threading.Lock()

    def _fn(self, kind: str) -> Callable[..., Any]:
        ref = self._refs[kind]
        if not ref:
            raise PipelineGeneratorError(
                503,
                f"prompt-box {kind} not configured on this engine "
                f"(set DAP_PIPELINE_GENERATOR_{kind.upper()})",
            )
        with self._lock:
            fn = self._fns.get(kind)
            if fn is None:
                fn = _import_callable(ref)
                self._fns[kind] = fn
        return fn

    def _call(self, kind: str, *args: Any) -> Any:
        fn = self._fn(kind)
        future = _BOX_EXECUTOR.submit(fn, *args)
        try:
            return future.result(timeout=self._timeout_s)
        except FutureTimeout as exc:
            raise PipelineGeneratorError(
                504, f"prompt-box {kind} timed out after {self._timeout_s:g}s"
            ) from exc
        except Exception as exc:
            logger.warning("prompt-box %s raised %s: %s", kind, type(exc).__name__, exc)
            raise PipelineGeneratorError(
                502, f"prompt-box {kind} failed: {type(exc).__name__}"
            ) from exc

    def check(self, prompt: str) -> dict[str, Any]:
        result = self._call("check", prompt)
        if not isinstance(result, dict):
            raise PipelineGeneratorError(
                502, f"prompt-box check returned {type(result).__name__}, not an object"
            )
        return result

    def _cached_list(self, kind: str, *args: Any) -> list[Any]:
        key = (kind, *args)
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None and now - hit[0] < self._cache_s:
            return hit[1]
        result = self._call(kind, *args)
        if not isinstance(result, list):
            raise PipelineGeneratorError(
                502, f"prompt-box {kind} returned {type(result).__name__}, not a list"
            )
        with self._lock:
            self._cache[key] = (now, result)
        return result

    def rules(self) -> list[Any]:
        return self._cached_list("rules")

    def examples(self, n: int) -> list[Any]:
        return self._cached_list("examples", n)
