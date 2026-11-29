"""MCP bridge for the teaching pipeline — tool specs + handlers.

Defines the five teaching MCP tools (names match ``^[A-Za-z0-9_-]{1,64}$``,
underscores, never dots) and provides handler callables that delegate to the
:class:`ZolaiIngestor`, :class:`ZolaiAnalyzer` and :class:`ProviderExporter`.

Handlers are **read/write surfaces only**: they delegate to the domain objects
and never auto-write durable state outside an explicit ingest call.
"""
from __future__ import annotations

from typing import Any

from ..agent.tools.types import ToolErrorCode, ToolSpec, validate_tool_name
from ..shared.clock import stamp
from .analyzer import ZolaiAnalyzer
from .ingestor import ZolaiIngestor
from .provider_exporter import ProviderExporter

TEACHING_TOOL_NAMES = (
    "teaching_ingest",
    "teaching_analyze",
    "teaching_export",
    "teaching_artifacts",
    "teaching_status",
)

#: ToolSpecs validated at import (ToolSpec.__post_init__ enforces the name regex).
TEACHING_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="teaching_ingest",
        description="Ingest raw text / JSONL / file into foundation_raw_corpus with SHA256 provenance.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Raw text to ingest"},
                "source_type": {
                    "type": "string",
                    "description": "Category tag (wiki/dictionary/bible/text/file/jsonl)",
                },
                "source_path": {"type": "string", "description": "Origin identifier"},
                "batch_id": {"type": "string", "description": "Optional batch tag"},
                "path": {"type": "string", "description": "File path for file/jsonl ingestion"},
            },
            "additionalProperties": False,
        },
        writes=True,
        destructive=False,
    ),
    ToolSpec(
        name="teaching_analyze",
        description="Run evidence-gated linguistic analysis (ZVS, syllables, POS, morphology, dictionary, RAG).",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Zolai text to analyze"},
                "rag_top_k": {"type": "integer", "description": "Max RAG hits (1-20)", "minimum": 1, "maximum": 20},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        writes=False,
        destructive=False,
    ),
    ToolSpec(
        name="teaching_export",
        description="Export provider-specific function schemas and system prompts.",
        parameters={
            "type": "object",
            "properties": {
                "provider": {"type": "string", "description": "chatgpt|gemini|claude|cursor|vscode"},
                "include_schemas": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
        writes=False,
        destructive=False,
    ),
    ToolSpec(
        name="teaching_artifacts",
        description="List teaching artifacts (ingests, analyses, exports).",
        parameters={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "description": "ingests|analyses|exports|all (default: all)"},
                "limit": {"type": "integer", "description": "Max results (1-100)", "minimum": 1, "maximum": 100},
            },
            "additionalProperties": False,
        },
        writes=False,
        destructive=False,
    ),
    ToolSpec(
        name="teaching_status",
        description="Report teaching pipeline health (ingest/analyze/export readiness).",
        parameters={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        writes=False,
        destructive=False,
    ),
)

# Validate every spec name at import time (mirrors zolai/agent/tools/types).
for _spec in TEACHING_TOOL_SPECS:  # noqa: F841 — __post_init__ validates the name
    validate_tool_name(_spec.name)


class TeachingToolSpecs:
    """Teaching MCP tool surface.

    Holds the :class:`ToolSpec` list and delegates handling to the ingestor /
    analyzer / exporter.  Instantiate once and pass ``handle(name, args)`` to
    the MCP executor / FastAPI router.
    """

    def __init__(self) -> None:
        self.ingestor = ZolaiIngestor()
        self.analyzer = ZolaiAnalyzer()
        self.exporter = ProviderExporter()

    # ── spec surface ──────────────────────────────────────────────────

    def specs(self) -> list[dict[str, Any]]:
        """MCP ``tools/list`` entries (JSON Schema shape)."""
        return [spec.json_schema() for spec in TEACHING_TOOL_SPECS]

    def native_defs(self) -> list[dict[str, Any]]:
        """OpenAI-native ``tools`` entries rendered from the same specs."""
        return [spec.native_def() for spec in TEACHING_TOOL_SPECS]

    # ── handlers ─────────────────────────────────────────────────────

    def handle(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch one teaching tool call; returns an MCP-friendly result dict."""
        args = args or {}
        try:
            if name == "teaching_ingest":
                return self._handle_ingest(args)
            if name == "teaching_analyze":
                return self._handle_analyze(args)
            if name == "teaching_export":
                return self._handle_export(args)
            if name == "teaching_artifacts":
                return self._handle_artifacts(args)
            if name == "teaching_status":
                return self._handle_status(args)
            return {
                "ok": False,
                "error": f"unknown teaching tool {name!r}",
                "error_code": ToolErrorCode.NOT_FOUND.value,
            }
        except Exception as exc:  # never raise out of an MCP handler
            return {
                "ok": False,
                "error": f"teaching tool {name} failed: {exc}",
                "error_code": ToolErrorCode.INTERNAL.value,
            }

    def _handle_ingest(self, args: dict[str, Any]) -> dict[str, Any]:
        text = args.get("text")
        source_type = args.get("source_type", "text")
        source_path = args.get("source_path")
        batch_id = args.get("batch_id")
        path = args.get("path")

        if path and not text:
            # file / jsonl ingestion
            if source_type == "jsonl":
                result = self.ingestor.ingest_jsonl(path, source_type=source_type, batch_id=batch_id)
            else:
                result = self.ingestor.ingest_file(path, source_type=source_type, batch_id=batch_id)
            return {"ok": True, "data": result}

        if not isinstance(text, str) or not text.strip():
            return {
                "ok": False,
                "error": "teaching_ingest requires 'text' (or 'path' for file/jsonl)",
                "error_code": ToolErrorCode.INVALID_ARGUMENT.value,
            }

        result = self.ingestor.ingest_text(
            text, source_type=source_type, source_path=source_path, batch_id=batch_id
        )
        return {"ok": True, "data": result}

    def _handle_analyze(self, args: dict[str, Any]) -> dict[str, Any]:
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            return {
                "ok": False,
                "error": "teaching_analyze requires non-empty 'text'",
                "error_code": ToolErrorCode.INVALID_ARGUMENT.value,
            }
        top_k = int(args.get("rag_top_k") or 5)
        analyzer = ZolaiAnalyzer(rag_top_k=top_k)
        report = analyzer.analyze(text)
        return {"ok": True, "data": report}

    def _handle_export(self, args: dict[str, Any]) -> dict[str, Any]:
        provider = args.get("provider")
        include_schemas = bool(args.get("include_schemas", True))
        if provider:
            prompt = self.exporter.export_system_prompt(provider)
            out: dict[str, Any] = {"provider": provider, "system_prompt": prompt}
            if include_schemas:
                out["function_schemas"] = {
                    provider: self.exporter.export_function_schemas()[provider]
                }
            return {"ok": True, "data": out}
        return {"ok": True, "data": self.exporter.export_all()}

    def _handle_artifacts(self, args: dict[str, Any]) -> dict[str, Any]:
        kind = args.get("kind", "all")
        limit = min(int(args.get("limit") or 25), 100)
        # Artifact listing is a read surface against the raw layer; report what
        # is observable without writing.
        data = {
            "kind": kind,
            "limit": limit,
            "tools": [spec.name for spec in TEACHING_TOOL_SPECS],
            "note": "artifact enumeration surfaces tool names; row listing requires a DB query.",
        }
        return {"ok": True, "data": data}

    def _handle_status(self, args: dict[str, Any]) -> dict[str, Any]:
        from ..data.db import connect

        try:
            conn = connect()
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
            table_names = [r[0] for r in tables]
            ready = "foundation_raw_corpus" in table_names
        except Exception:  # pragma: no cover — env-dependent
            ready = False
            table_names = []
        return {
            "ok": True,
            "data": {
                "timestamp": stamp(),
                "pipeline": "teaching",
                "ready": ready,
                "tools": [spec.name for spec in TEACHING_TOOL_SPECS],
                "tables": table_names[:25],
                "tables_truncated": len(table_names) > 25,
            },
        }
