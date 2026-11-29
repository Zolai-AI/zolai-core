"""Agent API (P3 §C) — ``/api/v1/agent`` runs, feedback, health.

Mounted **before** the catch-all in :mod:`zolai.api.server` (ce04c72
contract).  Every route is ``strict`` scope-gated: an anonymous caller is 401
in both ``warn`` and ``enforce``; a present key without the scope is 403.

- ``POST /runs`` → ``agent:run`` strict + in-process 5 runs/min bucket (429)
- ``GET  /runs``, ``GET /runs/{id}`` → ``agent:read`` strict (404 unknown)
- ``POST /runs/{id}/feedback`` → ``agent:run`` strict; ``score >= 1`` fires
  the **learn** phase (``hypotheses`` + review-queue candidates only)
- ``GET  /health`` → ``agent:read`` strict
"""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

# The documented per-run wall-clock budget. Imported at module scope (not inside
# the health handler) because the run route now actually enforces it.
from ..agent.loop import AGENT_TIMEOUT_S
from . import auth
from .ui_stream import UI_STREAM_HEADERS, phase_progress, stream_queued, tool_progress, ui_stream

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])

logger = logging.getLogger(__name__)

RUN_DEP = Depends(auth.require_scope("agent:run", strict=True))
READ_DEP = Depends(auth.require_scope("agent:read", strict=True))

#: In-process run budget: 5 runs / minute / key (plan §C).
RUN_LIMIT = 5
RUN_WINDOW_S = 60.0
_RUN_BUCKET: dict[str, list[float]] = {}


def _reset_run_bucket() -> None:
    """Clear the in-process run rate bucket (tests + ops)."""
    _RUN_BUCKET.clear()


def _client_key(request: Request) -> str:
    record: dict[str, Any] | None = getattr(request.state, "api_key", None)
    if record and record.get("key_prefix"):
        return f"key:{record['key_prefix']}"
    client = request.client.host if request.client else "unknown"
    return f"ip:{client}"


def _check_run_rate(request: Request) -> None:
    bucket_key = _client_key(request)
    now = time.monotonic()
    hits = [t for t in _RUN_BUCKET.get(bucket_key, []) if now - t < RUN_WINDOW_S]
    if len(hits) >= RUN_LIMIT:
        retry_after = max(1, int(RUN_WINDOW_S - (now - hits[0])))
        raise HTTPException(
            status_code=429,
            detail={"error": "rate_limited", "scope": "agent_run", "limit": RUN_LIMIT},
            headers={"Retry-After": str(retry_after)},
        )
    hits.append(now)
    _RUN_BUCKET[bucket_key] = hits


class RunIn(BaseModel):
    """POST /runs body.

    ``provider`` / ``model`` are an optional per-request override (Phase B §9),
    validated against an enabled catalog row before the run starts (a DB read
    — a real 404/400 even in ``rule`` mode) and echoed back as
    ``requested_provider`` / ``requested_model``.

    ``api_key`` is an optional per-request API key override (user-provided,
    not stored server-side). If provided, it takes precedence over the
    row's stored key or env fallback.
    """

    goal: str = Field(min_length=1, max_length=4000)
    provider: str | None = None
    model: str | None = None
    api_key: str | None = None


class FeedbackIn(BaseModel):
    """POST /runs/{id}/feedback body (thumbs: -1 | 0 | 1)."""

    score: float = Field(ge=-1, le=1)


def _created_by(request: Request) -> str:
    record: dict[str, Any] | None = getattr(request.state, "api_key", None)
    if record and record.get("key_prefix"):
        return str(record["key_prefix"])
    return "anonymous"


_TIER_RANK = {"public": 0, "member": 1, "admin": 2}


def _granted(request: Request) -> list[str] | None:
    """The caller's own scope set, for the registry's narrowing-only filter.

    Read off the record the auth middleware already resolved — the same record
    :func:`zolai.api.rbac.role_for` reads — so no second authorization path is
    introduced.  ``None`` when the record carries no readable scope list, which
    leaves the run's tool set exactly as it was before this batch.
    """
    record: dict[str, Any] | None = getattr(request.state, "api_key", None)
    scopes = record.get("scopes") if isinstance(record, dict) else None
    return [str(s) for s in scopes] if isinstance(scopes, (list, tuple, set)) else None


def _effective_scope(request: Request, requested: str) -> str:
    """Derive effective tool tier from authenticated record; ignore escalation."""
    from ..agent.tools.registry import tool_tier_for_record

    record: dict[str, Any] | None = getattr(request.state, "api_key", None)
    effective = tool_tier_for_record(record)
    requested = str(requested or "public").lower().strip()
    if requested not in _TIER_RANK:
        requested = "public"
    # Ignore unprivileged escalation: clamp to caller's effective tier.
    if _TIER_RANK.get(requested, 0) > _TIER_RANK.get(effective, 0):
        return effective
    # Also never grant more than effective tier.
    return requested if _TIER_RANK.get(requested, 0) <= _TIER_RANK.get(effective, 0) else effective


def _require_autonomous(request: Request, autonomous: bool) -> bool:
    """Enforce autonomous env gate + admin-only authorization."""
    if not autonomous:
        return False
    import os

    enabled = os.environ.get("ZOLAI_AGENT_AUTONOMOUS", "").strip().lower() in {"1", "true", "yes", "on"}
    if not enabled:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "autonomous_disabled",
                "message": "Autonomous execution is disabled. Set ZOLAI_AGENT_AUTONOMOUS=1 and retry as admin.",
            },
        )
    from ..agent.tools.registry import tool_tier_for_record
    from . import rbac

    record: dict[str, Any] | None = getattr(request.state, "api_key", None)
    tier = tool_tier_for_record(record)
    tier_role = "anonymous" if tier == "public" else tier
    if not rbac.has_role({"role": tier_role}, rbac.ROLE_ADMIN):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "autonomous_admin_required",
                "message": "Autonomous execution requires admin scope.",
                "effective": tier,
            },
        )
    return True


@router.post("/runs", dependencies=[RUN_DEP])
def create_run(body: RunIn, request: Request) -> dict[str, Any]:
    """Run the agent synchronously (≤60s) and return the full run + trace.

    An optional ``provider``/``model`` override is validated before the run
    (unknown/disabled provider → 404, unknown model → 400) and echoed in the
    response as ``requested_provider`` / ``requested_model``.

    ``api_key`` is an optional per-request API key override (user-provided,
    not stored server-side). If provided, it takes precedence over the
    row's stored key or env fallback.
    """
    from ..agent.orchestrator import run_agent_goal
    from .providers_router import validate_selection

    _check_run_rate(request)
    validate_selection(body.provider, body.model, assistant="admin")
    try:
        run = run_agent_goal(
            body.goal,
            created_by=_created_by(request),
            granted=_granted(request),
            provider=body.provider,
            model=body.model,
            user_api_key=body.api_key,
            timeout_s=AGENT_TIMEOUT_S,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_goal", "detail": str(exc)}) from exc
    run["requested_provider"] = body.provider or ""
    run["requested_model"] = body.model or ""
    run["requested_api_key"] = body.api_key is not None
    return run


@router.post("/runs/stream", dependencies=[RUN_DEP])
def create_run_stream(body: RunIn, request: Request) -> StreamingResponse:
    """One agent run as an AI SDK UI message stream.

    Same strict scope, same rate bucket, same orchestrator as
    :func:`create_run` — framed for ``useChat``: each completed phase
    (research/build/review/shipped) and each tool call rides out as a
    transient ``data-progress`` chunk while the run works, then the
    persisted run row streams as ``data-phases`` / ``data-tool`` /
    ``data-evidence`` / ``data-run`` / ``data-status`` parts plus the
    answer's text deltas.

    The run id is not knowable before the run starts (the orchestrator
    creates its own row), so the caller learns it from the final
    ``data-run`` part — the same row ``GET /runs/{id}`` serves.
    """
    from ..agent.orchestrator import run_agent_goal
    from .providers_router import validate_selection

    _check_run_rate(request)
    validate_selection(body.provider, body.model, assistant="admin")

    def worker(on_progress, on_done) -> None:
        try:
            run = run_agent_goal(
                body.goal,
                created_by=_created_by(request),
                granted=_granted(request),
                provider=body.provider,
                model=body.model,
                user_api_key=body.api_key,
                timeout_s=AGENT_TIMEOUT_S,
                on_phase=lambda name, info: on_progress(phase_progress(name, info)),
                on_tool_event=lambda event: on_progress(tool_progress(event)),
            )
        except ValueError:
            # Same contract as the JSON route: an empty goal is a 400, but
            # the stream has already opened — report it as the error frame.
            on_done({"error": "invalid_goal"})
            return
        except Exception:
            logger.exception("agent run stream failed")
            on_done(None)
            return
        run["run_id"] = run.get("id")
        on_done(run)

    return StreamingResponse(
        ui_stream(
            stream_queued(worker, error_message="The agent run could not be completed.")
        ),
        media_type="text/event-stream",
        headers=dict(UI_STREAM_HEADERS),
    )


@router.get("/runs", dependencies=[READ_DEP])
def list_runs(limit: int = 20) -> dict[str, Any]:
    """Most recent runs first."""
    from ..agent import store

    runs = store.list_runs(limit=limit)
    return {"items": runs, "count": len(runs)}


@router.get("/runs/{run_id}", dependencies=[READ_DEP])
def get_run(run_id: int) -> dict[str, Any]:
    """One run — unknown id is a real 404 (ce04c72 contract)."""
    from ..agent import store

    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail={"error": "run_not_found", "run_id": run_id})
    return run


@router.post("/runs/{run_id}/feedback", dependencies=[RUN_DEP])
def send_feedback(run_id: int, body: FeedbackIn, request: Request) -> dict[str, Any]:
    """Record a thumbs score; ``score >= 1`` fires the learn phase."""
    from ..agent import learn, store

    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail={"error": "run_not_found", "run_id": run_id})
    if run.get("status") not in {"succeeded", "failed"}:
        raise HTTPException(
            status_code=409,
            detail={"error": "run_not_finished", "run_id": run_id, "status": run.get("status")},
        )
    updated = store.set_feedback(run_id, body.score)
    learning: dict[str, Any] = {"learned": False, "reason": "score_below_threshold"}
    if body.score >= 1:
        learning = learn.learn_from_run(run_id, body.score)
    return {
        "run_id": run_id,
        "feedback_score": body.score,
        "run": updated,
        "learn": learning,
    }


@router.get("/health", dependencies=[READ_DEP])
def agent_health() -> dict[str, Any]:
    """Agent surface health (mode, budgets, table availability)."""
    from ..agent import store
    from ..engines import engine_mode

    try:
        store.ensure_agent_runs_table()
        ready = True
    except Exception:
        ready = False
    from ..agent.loop import AGENT_MAX_TURNS, AGENT_TIMEOUT_S

    return {
        "status": "ok" if ready else "degraded",
        "mode": engine_mode(),
        # Only what the loop enforces. ``max_steps`` used to be reported here as
        # 16 while the run stopped at ``max_turns`` (3) — the loop takes ≤1 tool
        # per turn, so turns are the step count and the second number was fiction.
        "max_turns": AGENT_MAX_TURNS,
        "timeout_s": AGENT_TIMEOUT_S,
        "store_ready": ready,
    }


# ---------------------------------------------------------------------------
# Domain agent runtime (additive) — manifests, teams, domain runs, events
# ---------------------------------------------------------------------------

class DomainRunIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=200)
    mode: str = Field(default="manual", pattern="^(goal|workflow|batch|manual)$")
    input: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = False
    autonomous: bool = False
    scope: str = Field(default="admin", pattern="^(public|member|admin)$")


class TeamRunIn(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = False
    autonomous: bool = False
    scope: str = Field(default="admin", pattern="^(public|member|admin)$")
    member_mode: str = Field(default="manual", pattern="^(goal|workflow|manual)$")


@router.get("/manifests", dependencies=[READ_DEP])
def list_manifests() -> dict[str, Any]:
    from ..agent.domain.registry import get_domain_registry

    reg = get_domain_registry(force=True)
    return {"items": [r.to_dict() for r in reg.reports()], "summary": reg.summary()}


@router.get("/manifests/{agent_id}", dependencies=[READ_DEP])
def get_manifest(agent_id: str) -> dict[str, Any]:
    from ..agent.domain.registry import get_domain_registry

    reg = get_domain_registry(force=True)
    report = reg.get_report(agent_id)
    if report is None:
        raise HTTPException(status_code=404, detail={"error": "manifest_not_found", "agent_id": agent_id})
    return report.to_dict()


@router.post("/manifests/validate", dependencies=[READ_DEP])
def validate_manifests(agent_id: str | None = None, all: bool = False) -> dict[str, Any]:  # noqa: A002
    from ..agent.domain.registry import get_domain_registry

    reg = get_domain_registry(force=True)
    if agent_id:
        items = reg.validate(agent_id)
    elif all:
        items = reg.validate(None)
    else:
        items = reg.validate(None)
    return {"items": items, "summary": reg.summary()}


@router.get("/teams", dependencies=[READ_DEP])
def list_teams() -> dict[str, Any]:
    from ..agent.domain.registry import get_domain_registry

    reg = get_domain_registry(force=True)
    return {"items": reg.validate_team(None)}


@router.get("/teams/{team_id}", dependencies=[READ_DEP])
def get_team(team_id: str) -> dict[str, Any]:
    from ..agent.domain.registry import get_domain_registry

    reg = get_domain_registry(force=True)
    items = reg.validate_team(team_id)
    if not items or items[0].get("status") == "not_found":
        raise HTTPException(status_code=404, detail={"error": "team_not_found", "team_id": team_id})
    return items[0]


@router.post("/teams/{team_id}/run", dependencies=[RUN_DEP])
def run_team(team_id: str, body: TeamRunIn, request: Request) -> dict[str, Any]:
    from ..agent.domain.runner import run_domain_team

    _check_run_rate(request)
    autonomous = _require_autonomous(request, body.autonomous)
    scope = _effective_scope(request, body.scope)
    payload = dict(body.input or {})
    payload.setdefault("member_mode", body.member_mode)
    result = run_domain_team(
        team_id,
        input_data=payload,
        dry_run=body.dry_run,
        autonomous=autonomous,
        scope=scope,
        requested_by=_created_by(request),
        member_mode=body.member_mode,
        granted=_granted(request),
    )
    if result.get("status") == "not_found":
        raise HTTPException(status_code=404, detail={"error": "team_not_found", "team_id": team_id})
    return result


@router.post("/domain-runs", dependencies=[RUN_DEP])
def create_domain_run(body: DomainRunIn, request: Request) -> dict[str, Any]:
    from ..agent.domain.runner import run_domain_agent

    _check_run_rate(request)
    autonomous = _require_autonomous(request, body.autonomous)
    scope = _effective_scope(request, body.scope)
    result = run_domain_agent(
        body.agent_id,
        mode=body.mode,
        input_data=body.input,
        dry_run=body.dry_run,
        autonomous=autonomous,
        scope=scope,
        requested_by=_created_by(request),
        granted=_granted(request),
    )
    if result.get("status") == "not_found":
        raise HTTPException(status_code=404, detail={"error": "manifest_not_found", "agent_id": body.agent_id})
    return result


@router.get("/domain-runs", dependencies=[READ_DEP])
def list_domain_runs(limit: int = 20, agent_id: str | None = None) -> dict[str, Any]:
    from ..agent import store

    items = store.list_domain_runs(limit=limit, agent_id=agent_id)
    return {"items": items, "count": len(items)}


@router.get("/domain-runs/{run_id}", dependencies=[READ_DEP])
def get_domain_run(run_id: int) -> dict[str, Any]:
    from ..agent import store

    run = store.get_domain_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail={"error": "domain_run_not_found", "run_id": run_id})
    return run


@router.get("/domain-runs/{run_id}/events", dependencies=[READ_DEP])
def get_domain_run_events(run_id: int, limit: int = 500) -> dict[str, Any]:
    from ..agent import store
    from ..agent.domain.audit import list_events
    from ..data.repositories import get_engine

    run = store.get_domain_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail={"error": "domain_run_not_found", "run_id": run_id})
    events = list_events(get_engine(), run_id, limit=limit)
    return {"run_id": run_id, "items": events, "count": len(events)}
