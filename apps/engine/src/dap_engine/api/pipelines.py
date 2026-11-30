"""REST CRUD for pipelines."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, NoReturn

from dap_runtimes import RuntimeRegistry
from dap_types import Pipeline
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from dap_engine.api.backend_profiles import inspect_backend_profiles
from dap_engine.api.deps import get_registry, get_session
from dap_engine.api.pipeline_bundles import (
    PipelineBundleError,
    build_pipeline_export,
    fetch_pipeline_import_request_from_url,
    materialise_pipeline_import,
)
from dap_engine.api.pipeline_generator import (
    EXAMPLES_MAX,
    GenerateCheckRequest,
    GeneratedPipeline,
    GeneratePipelineRequest,
    PipelineGeneratorError,
    PipelineGeneratorStatus,
    PromptBox,
    run_generator,
)
from dap_engine.api.run_callable_preflight import inspect_pipeline_callables
from dap_engine.api.schemas import (
    BackendProfilesInspectionResponse,
    PipelineExport,
    PipelineImportRequest,
)
from dap_engine.api.visitor_scope import (
    PACKAGE_DIR_HEADER,
    VisitorScope,
    enforce_visitor_path_scope,
    get_visitor_scope,
    stamp_visitor_pipeline,
    visitor_pipeline_filter,
)
from dap_engine.auth.audit import record_audit_event
from dap_engine.auth.users import current_active_user
from dap_engine.contracts import PipelineCreate, PipelineUiMetadataPatch, PipelineUpdate
from dap_engine.execution import ValidationResult, validate_pipeline_dag
from dap_engine.persistence import repository as repo
from dap_engine.persistence.models import PipelineORM, PipelineVersionORM, UserORM

logger = logging.getLogger("dap.engine.pipelines")

# Every route checks ``{pipeline_id}`` against the caller's visitor scope (#1096).
router = APIRouter(
    prefix="/pipelines",
    tags=["pipelines"],
    dependencies=[Depends(enforce_visitor_path_scope)],
)


def _raise_bundle_http_error(exc: PipelineBundleError) -> NoReturn:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("")
def list_pipelines(
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
    scope: VisitorScope | None = Depends(get_visitor_scope),
    archived: bool = Query(default=False),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
) -> dict[str, Any]:
    items, total = repo.list_pipelines(
        session,
        actor_id=user.id,
        is_admin=user.is_superuser,
        archived=archived,
        offset=offset,
        limit=limit,
        extra_where=visitor_pipeline_filter(scope),
    )
    return {
        "items": [p.model_dump(mode="json") for p in items],
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": offset + limit < total,
    }


def _enforce_validation(payload: PipelineCreate, session: Session) -> ValidationResult:
    """Run the DAG validator and raise 422 on any errors.

    Used by ``create_pipeline`` and ``update_pipeline`` so a structurally
    broken or cohesion-incomplete pipeline can never land in the DB.
    The standalone ``POST /pipelines/validate`` endpoint stays intact —
    it's still useful for live feedback in the Pipeline Designer
    *before* the user clicks Save.

    Warnings are not fatal — they're operator hints (unused outputs,
    conflicting writers, etc.) and get logged here so operators see
    them in engine output. They also ride along on the 422 ``detail``
    when validation does fail, in case a related warning makes the
    error easier to interpret.
    """
    result = validate_pipeline_dag(payload, session)
    if result.warnings:
        logger.warning(
            "pipeline validation warnings: %s",
            "; ".join(result.warnings),
        )
    if not result.valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "errors": result.errors,
                "warnings": result.warnings,
            },
        )
    return result


def _update_to_create_shape(payload: PipelineUpdate) -> PipelineCreate:
    """Adapt a ``PipelineUpdate`` into a ``PipelineCreate`` for the validator.

    The DAG validator only inspects ``entry_point`` / ``nodes`` /
    ``edges`` / ``defaults`` — fields shared between the two types.
    Update-specific nullables (``name``, ``description``) get
    placeholders that satisfy the Create model's ``min_length=1``
    constraint without leaking into the actual DB write (the repo
    handles the update via the original ``PipelineUpdate``).
    """
    return PipelineCreate(
        name=payload.name or "(unchanged)",
        description=payload.description or "",
        schema_version=payload.schema_version,
        state_schema_ref=payload.state_schema_ref,
        entry_point=payload.entry_point,
        nodes=payload.nodes,
        edges=payload.edges,
        defaults=payload.defaults,
        backend_profiles=payload.backend_profiles,
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=Pipeline)
def create_pipeline(
    payload: PipelineCreate,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
    scope: VisitorScope | None = Depends(get_visitor_scope),
) -> Pipeline:
    """Create a pipeline (v1). Rejects invalid DAGs with 422 (#120).

    Validation happens *before* the DB write so a broken pipeline
    can never become persistent. The same checks the Pipeline
    Designer surfaces interactively are now enforced server-side.
    """
    _enforce_validation(payload, session)
    pipeline = repo.create_pipeline(session, payload, user_id=user.id)
    if scope is not None:
        stamp_visitor_pipeline(session, pipeline.id, scope)
    return pipeline


@router.post("/validate", response_model=ValidationResult)
def validate_pipeline(
    payload: PipelineCreate,
    session: Session = Depends(get_session),
    _user: UserORM = Depends(current_active_user),
) -> ValidationResult:
    """Pre-save DAG validation — used by Pipeline Designer before submitting.

    Returns 200 with `valid: false` and a list of errors when invalid;
    422 only on Pydantic-level errors (malformed body). The save
    endpoints (``POST`` / ``PUT``) call the same validator and turn
    any errors into 422 — this endpoint stays as the live-feedback
    surface so the Designer can show diagnostics without committing.

    Auth-required even though it's read-only: the validator hits the
    agents table to check ``node.agent_id`` references, so leaving it
    open would leak which agent ids exist in the DB to anonymous
    callers. The ``_user`` parameter exists purely to wire the auth
    dependency — its value isn't read, the leading underscore signals
    that to readers and to ``ruff`` rule ``PLW0613``.
    """
    return validate_pipeline_dag(payload, session)


@router.post(
    "/import",
    status_code=status.HTTP_201_CREATED,
    response_model=Pipeline,
)
def import_pipeline(
    payload: PipelineImportRequest,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
    scope: VisitorScope | None = Depends(get_visitor_scope),
    package_dir: str | None = Header(
        default=None,
        alias=PACKAGE_DIR_HEADER,
        description=(
            "Visitor-scoped imports only: the generator's package_dir, removed with "
            "the pipeline when it expires. Ignored otherwise."
        ),
    ),
) -> Pipeline:
    """Create a new pipeline (v1) from an exported JSON payload (#124).

    Pure file-upload path: the caller embeds the entire bundle JSON
    in the request body. For the URL-based registry flow see
    ``POST /pipelines/import-from-url``.

    Visitor-scoped (#1096): always a NEW pipeline owned by the visitor
    session (no reuse by id or name, which would hand over another
    visitor's row), with an expiry.
    """
    try:
        pipeline = materialise_pipeline_import(
            payload, session, user, always_create=scope is not None
        )
    except PipelineBundleError as exc:
        _raise_bundle_http_error(exc)
    if scope is not None:
        stamp_visitor_pipeline(
            session, pipeline.id, scope, package_dir=(package_dir or "").strip() or None
        )
    return pipeline


@router.post(
    "/import/inspect-backends",
    response_model=BackendProfilesInspectionResponse,
)
def inspect_pipeline_import_backends(
    payload: PipelineImportRequest,
    session: Session = Depends(get_session),
    _user: UserORM = Depends(current_active_user),
) -> BackendProfilesInspectionResponse:
    """Inspect backend profiles declared by a pipeline bundle.

    This is the read-only preflight endpoint for the dashboard's import
    configuration step. It accepts the same bundle envelope as
    ``POST /pipelines/import`` and returns only non-secret availability
    metadata; the actual import path remains unchanged.
    """
    return inspect_backend_profiles(payload, session)


# ---------------------------------------------------------------------------
# Private template registry — import from URL (#385)
# ---------------------------------------------------------------------------


class ImportFromUrlRequest(BaseModel):
    """Body of ``POST /pipelines/import-from-url`` (#385)."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(
        description=(
            "Absolute URL of a ``.pipeline-bundle.json`` file. Hostname "
            "must match an entry in ``DAP_TEMPLATE_REGISTRY_ALLOWED_HOSTS`` "
            "(set on the engine). HTTPS required except for ``localhost`` "
            "/ ``127.0.0.1`` (dev only)."
        )
    )


@router.post(
    "/import-from-url",
    status_code=status.HTTP_201_CREATED,
    response_model=Pipeline,
)
def import_pipeline_from_url(
    payload: ImportFromUrlRequest,
    request: Request,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
    scope: VisitorScope | None = Depends(get_visitor_scope),
) -> Pipeline:
    """Fetch a ``.pipeline-bundle.json`` from a trusted URL + import (#385).

    Iter 1 of the private template registry. The endpoint:

    1. Validates the URL against ``DAP_TEMPLATE_REGISTRY_ALLOWED_HOSTS``.
    2. GETs the bundle with a 10s timeout and a 10MB response cap.
    3. Optionally attaches ``Authorization: Bearer
       $DAP_TEMPLATE_REGISTRY_AUTH_TOKEN`` if the engine is configured
       with a token (private GitHub/GitLab repos).
    4. Parses the response as ``PipelineImportRequest`` and delegates
       to the shared import path.
    5. Writes a ``pipeline.imported_from_url`` audit event with the
       source URL and resulting pipeline id, so operators have an
       auditable trail of *where* each pipeline came from.

    Trust model: only operators with write access to the engine's
    config can add hosts to the allow-list, so a misbehaving user
    can't redirect the engine at an internal SSRF target.
    """
    cfg = request.app.state.config
    allowed_hosts: list[str] = cfg.template_registry_allowed_hosts or []
    auth_token: str | None = cfg.template_registry_auth_token

    try:
        fetched = fetch_pipeline_import_request_from_url(
            payload.url,
            allowed_hosts=allowed_hosts,
            auth_token=auth_token,
        )
        pipeline = materialise_pipeline_import(
            fetched.import_request, session, user, always_create=scope is not None
        )
    except PipelineBundleError as exc:
        _raise_bundle_http_error(exc)
    if scope is not None:
        stamp_visitor_pipeline(session, pipeline.id, scope)

    # Audit trail — operators need to know *where* this pipeline came
    # from later. Query strings/fragments are stripped by the fetch
    # helper before audit so accidental URL tokens don't land in logs.
    try:
        record_audit_event(
            session,
            user_id=user.id,
            event_type="pipeline.imported_from_url",
            event_data={"url": fetched.audit_url, "pipeline_id": pipeline.id},
        )
    except Exception:
        # Audit-log failures shouldn't block a successful import; we
        # already paid the network + bundle materialisation cost. The
        # repo layer logs the underlying error.
        logger.exception("audit-log write failed for imported pipeline %s", pipeline.id)

    return pipeline


# ---------------------------------------------------------------------------
# Prompt box — generate a bundle from a prompt (cortex#1774 S5)
# ---------------------------------------------------------------------------


@router.get("/generate", response_model=PipelineGeneratorStatus)
def pipeline_generator_status(
    request: Request,
    _user: UserORM = Depends(current_active_user),
) -> PipelineGeneratorStatus:
    """Whether this engine has a pipeline generator configured (the prompt box shows if so)."""
    return PipelineGeneratorStatus(
        enabled=bool(request.app.state.config.server.pipeline_generator_command)
    )


@router.post("/generate", response_model=GeneratedPipeline)
def generate_pipeline(
    payload: GeneratePipelineRequest,
    request: Request,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> GeneratedPipeline:
    """Turn a prompt into a pipeline bundle with the operator's generator.

    Returns the bundle only; nothing is imported. The dashboard imports it with
    ``POST /pipelines/import`` (so the usual import checks apply) or offers it
    as a JSON download. 503 = no generator configured, 422 = the generator
    refused the prompt, 502 = it failed or returned something that is not a
    valid bundle, 504 = it timed out.
    """
    server = request.app.state.config.server
    try:
        generated = run_generator(
            server.pipeline_generator_command,
            payload.prompt,
            server.pipeline_generator_timeout_seconds,
        )
    except PipelineGeneratorError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    try:
        record_audit_event(
            session,
            user_id=user.id,
            event_type="pipeline.generated",
            event_data={
                "name": generated.name,
                "nodes": generated.nodes,
                "prompt_chars": len(payload.prompt),
            },
        )
    except Exception:
        logger.exception("audit-log write failed for generated pipeline %s", generated.name)
    return generated


def _prompt_box(request: Request) -> PromptBox:
    """The app's :class:`PromptBox`, built on first use so imports stay lazy."""
    box: PromptBox | None = getattr(request.app.state, "prompt_box", None)
    if box is None:
        server = request.app.state.config.server
        box = PromptBox(
            check=server.pipeline_generator_check,
            rules=server.pipeline_generator_rules,
            examples=server.pipeline_generator_examples,
        )
        request.app.state.prompt_box = box
    return box


@router.post("/generate/check")
def check_pipeline_prompt(
    payload: GenerateCheckRequest,
    request: Request,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> dict[str, Any]:
    """Is this prompt worth a generation? The operator's check callable decides.

    Returns the callable's object verbatim (``viable``, ``rule_id``, ``reason``,
    ``missing``, ``would_need``, ``decided_by``, ``catalog_version``). Never runs
    the generator. 503 = not configured, 502 = the callable failed, 504 = it took
    longer than 3 s.
    """
    try:
        verdict = _prompt_box(request).check(payload.prompt)
    except PipelineGeneratorError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    try:
        record_audit_event(
            session,
            user_id=user.id,
            event_type="pipeline.generate_checked",
            event_data={"viable": verdict.get("viable"), "rule_id": verdict.get("rule_id")},
        )
    except Exception:
        logger.exception("audit-log write failed for prompt-box check")
    return verdict


@router.get("/generate/rules")
def list_pipeline_prompt_rules(
    request: Request,
    _user: UserORM = Depends(current_active_user),
) -> list[Any]:
    """The rules a prompt must meet (the box's rules popup); cached for 10 min."""
    try:
        return _prompt_box(request).rules()
    except PipelineGeneratorError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/generate/examples")
def list_pipeline_prompt_examples(
    request: Request,
    n: int = Query(default=3, ge=1, le=EXAMPLES_MAX),
    _user: UserORM = Depends(current_active_user),
) -> list[Any]:
    """``n`` example prompts (the box's chips); cached for 10 min per ``n``."""
    try:
        return _prompt_box(request).examples(n)
    except PipelineGeneratorError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/{pipeline_id}", response_model=Pipeline)
def get_pipeline(
    pipeline_id: str,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> Pipeline:
    try:
        return repo.get_pipeline(session, pipeline_id, actor_id=user.id, is_admin=user.is_superuser)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


class _PipelineProjectRef(BaseModel):
    id: str
    name: str
    kinds: list[str]


class PipelineUsageResponse(BaseModel):
    """Projects that bind this pipeline, and as which workflow kind(s) (#697)."""

    projects: list[_PipelineProjectRef]


@router.get("/{pipeline_id}/usage", response_model=PipelineUsageResponse)
def get_pipeline_usage(
    pipeline_id: str,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> PipelineUsageResponse:
    """Which projects bind this pipeline (and as what workflow kind) — the
    symmetric 'used in' for pipelines (#697). Gated on pipeline ownership."""
    try:
        repo.get_pipeline(session, pipeline_id, actor_id=user.id, is_admin=user.is_superuser)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    projects = repo.projects_using_pipelines(session, [pipeline_id])
    return PipelineUsageResponse(
        projects=[
            _PipelineProjectRef(id=pid, name=name, kinds=[kind for kind, _ in binds])
            for pid, name, binds in projects
        ],
    )


class NodeReadiness(BaseModel):
    """Whether one ``python-func`` node's callable resolves on this engine."""

    node_id: str
    agent_id: str
    callable_path: str | None
    resolvable: bool
    error: str | None


class PipelineReadinessResponse(BaseModel):
    """Pre-run readiness of a pipeline's ``python-func`` nodes (#710 read-only).

    ``ready`` is true when every checked node's callable resolves. ``checks`` is
    empty for pipelines with no ``python-func`` nodes (nothing to resolve).
    """

    ready: bool
    checks: list[NodeReadiness]


@router.get("/{pipeline_id}/readiness", response_model=PipelineReadinessResponse)
def get_pipeline_readiness(
    pipeline_id: str,
    session: Session = Depends(get_session),
    registry: RuntimeRegistry = Depends(get_registry),
    user: UserORM = Depends(current_active_user),
) -> PipelineReadinessResponse:
    """Resolve every ``python-func`` node's callable without running it (#710).

    The read-only counterpart to the trigger-time preflight: it surfaces, before
    you start a run, which nodes can't run on this engine (e.g. ``dap-cortex``
    not installed, a wrong ``callable_path``, an import-time error) — the #1
    cryptic cause of mid-run cortex failures. Per-request, so a package
    installed after engine start shows ready on the next check. Gated on
    pipeline ownership.
    """
    try:
        pipeline = repo.get_pipeline(
            session, pipeline_id, actor_id=user.id, is_admin=user.is_superuser
        )
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    pipeline_version = session.scalar(
        select(PipelineVersionORM)
        .where(PipelineVersionORM.pipeline_id == pipeline_id)
        .where(PipelineVersionORM.version == pipeline.version)
    )
    if pipeline_version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pipeline version not found: {pipeline_id}@v{pipeline.version}",
        )

    checks = [
        NodeReadiness(
            node_id=c.node_id,
            agent_id=c.agent_id,
            callable_path=c.callable_path,
            resolvable=c.resolvable,
            error=c.error,
        )
        for c in inspect_pipeline_callables(session, pipeline_version, registry)
    ]
    return PipelineReadinessResponse(
        ready=all(c.resolvable for c in checks),
        checks=checks,
    )


@router.put("/{pipeline_id}", response_model=Pipeline)
def update_pipeline(
    pipeline_id: str,
    payload: PipelineUpdate,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> Pipeline:
    """Update a pipeline (creates a new version). Rejects invalid DAGs with 422 (#120).

    Same enforcement as ``POST /pipelines`` — a failed update never
    rolls a new version. Existing pipeline keeps its current version
    when validation fails.

    Existence is checked **before** the validator: an unknown
    ``pipeline_id`` should always return 404 regardless of whether
    the body would also fail DAG validation. Otherwise a typo in
    the URL plus a typo in the body would surface as 422 and hide
    the real "this id doesn't exist" cause.

    Ownership gates are inside ``repo.get_pipeline`` /
    ``repo.update_pipeline``: a non-admin probing someone else's
    pipeline_id gets 404, never 422 — the validator never runs on a
    foreign id, so the body shape can't leak through error details.
    """
    try:
        repo.get_pipeline(session, pipeline_id, actor_id=user.id, is_admin=user.is_superuser)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    _enforce_validation(_update_to_create_shape(payload), session)
    try:
        return repo.update_pipeline(
            session, pipeline_id, payload, actor_id=user.id, is_admin=user.is_superuser
        )
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.patch("/{pipeline_id}/ui-metadata", status_code=status.HTTP_204_NO_CONTENT)
def update_pipeline_ui_metadata(
    pipeline_id: str,
    payload: PipelineUiMetadataPatch,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> Response:
    """Merge dashboard layout metadata into the current version.

    Unlike ``PUT /pipelines/{id}``, this is intentionally versionless:
    drag/pan autosave should not create v2/v3 history rows.
    """
    try:
        repo.update_pipeline_ui_metadata(
            session,
            pipeline_id,
            payload,
            actor_id=user.id,
            is_admin=user.is_superuser,
        )
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{pipeline_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_pipeline(
    pipeline_id: str,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> Response:
    try:
        repo.archive_pipeline(session, pipeline_id, actor_id=user.id, is_admin=user.is_superuser)
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class PipelineKeepResponse(BaseModel):
    """Response of ``POST /pipelines/{id}/keep``: the visitor pipeline no longer expires."""

    id: str
    kept: bool
    expires_at: datetime | None


@router.post("/{pipeline_id}/keep", response_model=PipelineKeepResponse)
def keep_pipeline(
    pipeline_id: str,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
    scope: VisitorScope | None = Depends(get_visitor_scope),
) -> PipelineKeepResponse:
    """Keep a logged-in visitor's generated pipeline: it stops expiring (#1096).

    Visitor-scoped only: an unscoped call, or another session's id, is 404.
    An ``anon`` visitor is refused with 403 (log in to keep a pipeline).
    """
    row = session.get(PipelineORM, pipeline_id)
    if (
        scope is None
        or row is None
        or row.visitor_session != scope.session
        or (row.user_id != user.id and not user.is_superuser)
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Pipeline not found: {pipeline_id}"
        )
    if scope.kind != "user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="only a logged-in visitor can keep a pipeline",
        )
    row.kept = True
    row.expires_at = None
    row.visitor_kind = "user"
    session.flush()
    record_audit_event(
        session,
        user_id=user.id,
        event_type="pipeline.kept",
        event_data={"pipeline_id": pipeline_id},
    )
    return PipelineKeepResponse(id=row.id, kept=True, expires_at=None)


@router.get("/{pipeline_id}/versions", response_model=list[Pipeline])
def list_pipeline_versions(
    pipeline_id: str,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> list[Pipeline]:
    try:
        return repo.list_pipeline_versions(
            session, pipeline_id, actor_id=user.id, is_admin=user.is_superuser
        )
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{pipeline_id}/versions/{version}", response_model=Pipeline)
def get_pipeline_version(
    pipeline_id: str,
    version: int,
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> Pipeline:
    try:
        return repo.get_pipeline_version(
            session, pipeline_id, version, actor_id=user.id, is_admin=user.is_superuser
        )
    except repo.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get(
    "/{pipeline_id}/export",
    response_model=PipelineExport,
    # ``bundled_agents`` defaults to ``None`` on non-bundle exports;
    # ``exclude_none`` strips it from the JSON so Phase 1 wire format
    # stays exactly the way it was — no ``"bundled_agents": null``
    # noise in pipeline-only exports, and the field appears only when
    # the operator opted in via ``?bundle=true``.
    response_model_exclude_none=True,
)
def export_pipeline(
    pipeline_id: str,
    bundle: bool = Query(
        default=False,
        description=(
            "When true, include every agent the pipeline references in "
            "``bundled_agents`` so a target installation that doesn't "
            "have them yet can import the whole thing in one shot."
        ),
    ),
    session: Session = Depends(get_session),
    user: UserORM = Depends(current_active_user),
) -> PipelineExport:
    """Return a portable JSON shape of the pipeline (#124, #126).

    Strips per-installation fields (id, version, timestamps,
    archived_at) so the result can move between DAP installations
    or be checked into git. ``node.agent_id`` strings still point
    at the *source* installation's agent ids.

    With ``bundle=true`` (#126) the response also carries a
    ``bundled_agents`` map keyed by source agent id. The importer
    creates each agent, builds an ``old_id → new_id`` remap, and
    rewrites every ``node.agent_id`` before persisting the
    pipeline. Without the bundle, a target DB that's missing any
    referenced agent gets the standard 422 from the DAG validator.
    """
    try:
        return build_pipeline_export(
            session,
            pipeline_id,
            actor_id=user.id,
            is_admin=user.is_superuser,
            bundle=bundle,
        )
    except PipelineBundleError as exc:
        _raise_bundle_http_error(exc)
