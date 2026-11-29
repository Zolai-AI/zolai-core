"""Provider exporter — render the teaching pipeline for LLM / IDE providers.

Supported providers: ``chatgpt``, ``gemini``, ``claude``, ``cursor``,
``vscode``.  Each provider gets a system prompt shaped to its surface, plus
MCP tool definitions and OpenAI-style function schemas derived from the same
``ToolSpec`` family used by :mod:`zolai.agent.tools.types`.
"""
from __future__ import annotations

from typing import Any

from ..agent.tools.types import ToolSpec, validate_tool_name

#: Tool names must match ``^[A-Za-z0-9_-]{1,64}$`` — underscores, never dots.
TEACHING_TOOLS = (
    ToolSpec(
        name="teaching_ingest",
        description="Ingest raw text / JSONL / file into the teaching raw layer.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Raw text to ingest"},
                "source_type": {"type": "string", "description": "Category tag (wiki/dictionary/bible/text)"},
                "source_path": {"type": "string", "description": "Origin identifier"},
                "batch_id": {"type": "string", "description": "Optional batch tag"},
            },
            "required": ["text"],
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
                "rag_top_k": {"type": "integer", "description": "Max RAG hits", "minimum": 1, "maximum": 20},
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
                "provider": {
                    "type": "string",
                    "description": "chatgpt | gemini | claude | cursor | vscode",
                },
                "include_schemas": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
        writes=False,
        destructive=False,
    ),
    ToolSpec(
        name="teaching_artifacts",
        description="List teaching artifacts (ingested records, analysis reports, exports).",
        parameters={
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "ingests | analyses | exports | all",
                    "default": "all",
                },
                "limit": {"type": "integer", "description": "Max results", "minimum": 1, "maximum": 100},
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

#: All spec names validated at import time (raises on a bad name).
for _spec in TEACHING_TOOLS:  # noqa: F841 — side effect: validate_tool_name runs in __post_init__
    validate_tool_name(_spec.name)

_PROVIDERS = ("chatgpt", "gemini", "claude", "cursor", "vscode")


class ProviderExporter:
    """Export teaching-tool surfaces for each supported provider.

    Every provider shares the same underlying tool specs; only the system
    prompt and the wire shape (MCP vs OpenAI functions) differ per provider.
    """

    # ── system prompts per provider ───────────────────────────────────

    def _system_prompt(self, provider: str) -> str:
        base = (
            "You are the Zolai Knowledge Ingestion & Teaching assistant. "
            "You work exclusively with Zolai (Tedim) language data: ingest "
            "raw sources, run evidence-gated linguistic analysis (ZVS 2018, "
            "syllables, POS, morphology, dictionary, RAG), and export "
            "provider-specific function schemas.\n"
            "Rules: never invent Zolai words; report only dictionary-attested "
            "forms; never auto-write durable state — ingest/export are "
            "explicit user actions; all timestamps are ISO-8601 UTC."
        )
        if provider == "chatgpt":
            return base + "\nOutput via the `functions` tool-calling surface. Prefer concise JSON results."
        if provider == "gemini":
            return (
                base
                + "\nRespond through the Gemini function-calling protocol. Keep answers short and ZVS-compliant."
            )
        if provider == "claude":
            return base + "\nUse Claude tool_use blocks. Prefer concise, structured replies with evidence citations."
        if provider == "cursor":
            return base + "\nOperate within the Cursor agent loop; surface results as tool results the IDE can render."
        if provider == "vscode":
            return base + "\nExpose capabilities through the VS Code extension API surface; keep UI output minimal."
        raise ValueError(f"Unknown provider: {provider!r}")

    # ── exports ───────────────────────────────────────────────────────

    def export_mcp_tools(self) -> list[dict[str, Any]]:
        """MCP ``tools/list`` shape for every teaching tool spec."""
        return [spec.json_schema() for spec in TEACHING_TOOLS]

    def export_function_schemas(self) -> dict[str, list[dict[str, Any]]]:
        """OpenAI-style ``function`` schemas keyed by provider."""
        return {provider: [spec.json_schema() for spec in TEACHING_TOOLS] for provider in _PROVIDERS}

    def export_system_prompt(self, provider: str) -> str:
        """System prompt tailored to ``provider`` (chatgpt|gemini|claude|cursor|vscode)."""
        if provider not in _PROVIDERS:
            raise ValueError(f"Unknown provider: {provider!r}")
        return self._system_prompt(provider)

    def export_all(self) -> dict[str, Any]:
        """Everything: MCP tools, function schemas, and per-provider prompts."""
        return {
            "providers": list(_PROVIDERS),
            "mcp_tools": self.export_mcp_tools(),
            "function_schemas": self.export_function_schemas(),
            "system_prompts": {
                provider: self.export_system_prompt(provider) for provider in _PROVIDERS
            },
        }
