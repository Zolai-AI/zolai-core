"""Orchestra auto-fix hook for the teaching pipeline — non-destructive reporter.

``OrchestraHook.check_teaching_output()`` inspects the teaching surface
(ingestor / analyzer / exporter / MCP bridge) and reports broken APIs or
functions.  It is **read-only**: it never writes to the database, never
auto-fixes, and never mutates durable state.  It exists so the conductor can
decide whether to page a human or trigger a fix PR.
"""
from __future__ import annotations

from typing import Any

from ..shared.clock import stamp
from .analyzer import ZolaiAnalyzer
from .ingestor import ZolaiIngestor
from .mcp_bridge import TEACHING_TOOL_SPECS, TeachingToolSpecs
from .provider_exporter import _PROVIDERS, ProviderExporter


class OrchestraHook:
    """Non-destructive health check for the teaching pipeline.

    Reports broken APIs / functions without fixing them.  All checks are
    read-only probes: importing modules, instantiating domain objects, and
    calling read surfaces.  Nothing is written.
    """

    def __init__(self) -> None:
        self.ingestor = ZolaiIngestor()
        self.analyzer = ZolaiAnalyzer()
        self.exporter = ProviderExporter()
        self.bridge = TeachingToolSpecs()

    # ── public API ────────────────────────────────────────────────────

    def check_teaching_output(self) -> dict[str, Any]:
        """Run the full non-destructive report.

        Returns:
            dict with ``timestamp``, ``overall`` ("ok"|"degraded"|"broken"),
            and per-domain check results.  Never mutates state.
        """
        report: dict[str, Any] = {
            "timestamp": stamp(),
            "hook": "teaching",
            "checks": {},
            "broken": [],
            "warnings": [],
        }

        report["checks"]["imports"] = self._check_imports()
        report["checks"]["mcp_tools"] = self._check_mcp_tools()
        report["checks"]["analyzer"] = self._check_analyzer()
        report["checks"]["exporter"] = self._check_exporter()
        report["checks"]["db_read"] = self._check_db_read()

        report["broken"] = sorted(
            {name for check in report["checks"].values() for name in check.get("broken", [])}
        )
        report["warnings"] = sorted(
            {w for check in report["checks"].values() for w in check.get("warnings", [])}
        )

        if report["broken"]:
            report["overall"] = "broken"
        elif report["warnings"]:
            report["overall"] = "degraded"
        else:
            report["overall"] = "ok"
        return report

    # ── individual read-only checks ──────────────────────────────────

    def _check_imports(self) -> dict[str, Any]:
        """Verify every teaching module imports cleanly."""
        broken: list[str] = []
        modules = [
            "zolai.teaching.ingestor",
            "zolai.teaching.analyzer",
            "zolai.teaching.provider_exporter",
            "zolai.teaching.mcp_bridge",
            "zolai.teaching.orchestra_hook",
            "zolai.api.teaching_router",
        ]
        for mod in modules:
            try:
                __import__(mod)
            except Exception as exc:  # report, never fix
                broken.append(f"{mod}: {exc}")
        return {"broken": broken, "warnings": [], "modules": modules}

    def _check_mcp_tools(self) -> dict[str, Any]:
        """Every spec name must satisfy the OpenAI/MCP name grammar."""
        broken: list[str] = []
        for spec in TEACHING_TOOL_SPECS:
            try:
                spec.json_schema()
                spec.native_def()
            except Exception as exc:
                broken.append(f"teaching spec {spec.name}: {exc}")
        return {
            "broken": broken,
            "warnings": [],
            "tool_count": len(TEACHING_TOOL_SPECS),
            "tools": [s.name for s in TEACHING_TOOL_SPECS],
        }

    def _check_analyzer(self) -> dict[str, Any]:
        """Analyzer must instantiate and run a read-only analyze() on a probe."""
        broken: list[str] = []
        warnings: list[str] = []
        try:
            probe = "Pasian in gam hi"
            report = self.analyzer.analyze(probe)
            if not isinstance(report, dict) or "zvs" not in report:
                broken.append("analyzer.analyze returned incomplete report")
            if not report.get("evidence_gated", {}).get("all_attested", False):
                warnings.append("analyzer probe words not all dictionary-attested (expected for synthetic probe)")
        except Exception as exc:
            broken.append(f"analyzer.analyze raised: {exc}")
        return {"broken": broken, "warnings": warnings, "probe": "Pasian in gam hi"}

    def _check_exporter(self) -> dict[str, Any]:
        """Exporter must render MCP tools, function schemas and all prompts."""
        broken: list[str] = []
        warnings: list[str] = []
        try:
            mcp = self.exporter.export_mcp_tools()
            if len(mcp) != len(TEACHING_TOOL_SPECS):
                broken.append("exporter.mcp_tools count mismatch")
            schemas = self.exporter.export_function_schemas()
            for provider in _PROVIDERS:
                if provider not in schemas:
                    broken.append(f"exporter missing provider schema {provider}")
                try:
                    self.exporter.export_system_prompt(provider)
                except Exception as exc:
                    broken.append(f"exporter.system_prompt({provider}): {exc}")
            self.exporter.export_all()
        except Exception as exc:
            broken.append(f"exporter raised: {exc}")
        return {"broken": broken, "warnings": warnings, "providers": list(_PROVIDERS)}

    def _check_db_read(self) -> dict[str, Any]:
        """Read-only probe of the raw layer; reports absence as a warning, not a break."""
        warnings: list[str] = []
        try:
            from ..data.db import connect

            conn = connect()
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
            names = [r[0] for r in tables]
            if "foundation_raw_corpus" not in names:
                warnings.append("foundation_raw_corpus table absent — ingest will fail until migrations run")
        except Exception as exc:
            warnings.append(f"db read probe could not run: {exc}")
        return {"broken": [], "warnings": warnings}
