"""Teaching API router — POST/GET endpoints under ``/api/v1/teaching/*``.

Endpoints:
    POST   /api/v1/teaching/ingest     — ingest raw text / file
    POST   /api/v1/teaching/analyze    — evidence-gated linguistic analysis
    GET    /api/v1/teaching/export     — provider schemas + system prompt
    GET    /api/v1/teaching/artifacts  — list teaching artifacts
    GET    /api/v1/teaching/status     — pipeline health

Registered in :mod:`zolai.api.server` **before** the catch-all route so the
``/api/v1/teaching/*`` surface is never shadowed.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..teaching.analyzer import ZolaiAnalyzer
from ..teaching.ingestor import ZolaiIngestor
from ..teaching.mcp_bridge import TEACHING_TOOL_SPECS as _TEACHING_TOOL_SPECS
from ..teaching.mcp_bridge import TeachingToolSpecs
from ..teaching.provider_exporter import ProviderExporter
from .errors import internal_http_error

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/teaching", tags=["teaching"])


# ── request / response models ─────────────────────────────────────────


class IngestRequest(BaseModel):
    text: str = Field(..., description="Raw text to ingest")
    source_type: str = Field("text", description="Category tag (wiki/dictionary/bible/text)")
    source_path: str | None = Field(None, description="Origin identifier")
    batch_id: str | None = Field(None, description="Optional batch tag")


class AnalyzeRequest(BaseModel):
    text: str = Field(..., description="Zolai text to analyze")
    rag_top_k: int = Field(5, description="Max RAG hits (1-20)", ge=1, le=20)


class ExportRequest(BaseModel):
    provider: str | None = Field(None, description="chatgpt|gemini|claude|cursor|vscode")
    include_schemas: bool = Field(True)


# ── endpoints ─────────────────────────────────────────────────────────


@router.post("/ingest")
def ingest(req: IngestRequest) -> dict[str, Any]:
    """Ingest raw text into ``foundation_raw_corpus`` with SHA256 provenance."""
    try:
        ingestor = ZolaiIngestor()
        readiness = ingestor.check_readiness()
        if not readiness["ready"]:
            raise HTTPException(
                status_code=409,
                detail=readiness["message"],
            )
        result = ingestor.ingest_text(
            req.text,
            source_type=req.source_type,
            source_path=req.source_path,
            batch_id=req.batch_id,
        )
        return {"status": "ok", "data": result}
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="teaching.ingest",
            code="ingest_failed",
            message="The text could not be ingested into the teaching raw layer.",
        ) from exc


@router.post("/analyze")
def analyze(req: AnalyzeRequest) -> dict[str, Any]:
    """Run evidence-gated linguistic analysis over a Zolai text."""
    try:
        analyzer = ZolaiAnalyzer(rag_top_k=req.rag_top_k)
        report = analyzer.analyze(req.text)
        return {"status": "ok", "data": report}
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="teaching.analyze",
            code="analyze_failed",
            message="The text could not be analyzed. Check that the Zolai engines are importable.",
        ) from exc


@router.get("/export")
def export(
    provider: str | None = Query(None, description="chatgpt|gemini|claude|cursor|vscode"),
    include_schemas: bool = Query(True),
) -> dict[str, Any]:
    """Export provider-specific function schemas and system prompts."""
    try:
        exporter = ProviderExporter()
        if provider:
            data: dict[str, Any] = {
                "provider": provider,
                "system_prompt": exporter.export_system_prompt(provider),
            }
            if include_schemas:
                data["function_schemas"] = {
                    provider: exporter.export_function_schemas()[provider]
                }
        else:
            data = exporter.export_all()
        return {"status": "ok", "data": data}
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="teaching.export",
            code="export_failed",
            message="The teaching export could not be rendered.",
        ) from exc


@router.get("/artifacts")
def artifacts(
    kind: str = Query("all", description="ingests|analyses|exports|all"),
    limit: int = Query(25, description="Max results (1-100)", ge=1, le=100),
) -> dict[str, Any]:
    """List teaching artifacts (read-only surface)."""
    try:
        data = {
            "kind": kind,
            "limit": limit,
            "tools": [spec.name for spec in _TEACHING_TOOL_SPECS],
        }
        return {"status": "ok", "data": data}
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="teaching.artifacts",
            code="artifacts_failed",
            message="The teaching artifacts could not be listed.",
        ) from exc


@router.get("/status")
def status() -> dict[str, Any]:
    """Report teaching pipeline health (read-only probe)."""
    try:
        bridge = TeachingToolSpecs()
        result = bridge.handle("teaching_status", {})
        if not result.get("ok"):
            raise HTTPException(status_code=503, detail=result.get("error", "status unavailable"))
        return {"status": "ok", "data": result["data"]}
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="teaching.status",
            code="status_failed",
            message="The teaching status probe could not run.",
        ) from exc


# Expose the spec list so server / MCP can mount the same tool surface.
TEACHING_TOOL_SPECS = [spec.json_schema() for spec in _TEACHING_TOOL_SPECS]
