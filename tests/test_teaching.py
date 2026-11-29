"""Tests for the Zolai Knowledge Ingestion & Teaching Pipeline.

All DB tests use throwaway scratch databases (``tmp_path`` or ``:memory:``)
created through :func:`zolai.data.db.connect` — never the canonical store.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from zolai.api.teaching_router import IngestRequest, ingest
from zolai.data.db import connect
from zolai.teaching.analyzer import ZolaiAnalyzer
from zolai.teaching.ingestor import ZolaiIngestor
from zolai.teaching.mcp_bridge import TEACHING_TOOL_SPECS, TeachingToolSpecs
from zolai.teaching.orchestra_hook import OrchestraHook
from zolai.teaching.provider_exporter import ProviderExporter

TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

RAW_TABLE = "foundation_raw_corpus"


# ── fixtures ──────────────────────────────────────────────────────────


@pytest.fixture
def scratch_db(tmp_path) -> Path:
    """A throwaway SQLite DB with the raw layer table created."""
    db_file = tmp_path / "teaching_scratch.db"
    conn = connect(str(db_file))
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS {RAW_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_type TEXT NOT NULL,
            source_path TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            payload TEXT NOT NULL,
            imported_at TEXT NOT NULL
        )"""
    )
    conn.commit()
    conn.close()
    return db_file


@pytest.fixture
def ingestor(scratch_db: Path) -> ZolaiIngestor:
    return ZolaiIngestor(db_path=str(scratch_db))


# ── ingestor ──────────────────────────────────────────────────────────


class TestZolaiIngestor:
    def test_ingest_text_writes_raw_row(self, ingestor: ZolaiIngestor, scratch_db: Path):
        result = ingestor.ingest_text(
            "Pasian in gam hi",
            source_type="bible",
            source_path="genesis_1_1",
            batch_id="batch-1",
        )
        assert result["imported"] == 1
        assert result["skipped"] == 0
        assert result["errors"] == 0
        assert len(result["content_hash"]) == 64  # SHA256 hex

        conn = connect(str(scratch_db))
        rows = conn.execute(
            f"SELECT source_type, source_path, payload, imported_at FROM {RAW_TABLE} WHERE content_hash = :h",
            {"h": result["content_hash"]},
        ).fetchall()
        conn.close()
        assert len(rows) == 1
        assert rows[0][0] == "bible"
        assert rows[0][1] == "genesis_1_1"
        assert rows[0][3]  # imported_at non-empty

    def test_ingest_text_dedupes_by_hash(self, ingestor: ZolaiIngestor):
        first = ingestor.ingest_text("Pasian in gam hi", source_type="bible")
        second = ingestor.ingest_text("Pasian in gam hi", source_type="bible")
        assert first["imported"] == 1
        assert second["imported"] == 0
        assert second["skipped"] == 1
        assert first["content_hash"] == second["content_hash"]

    def test_ingest_jsonl(self, ingestor: ZolaiIngestor, tmp_path: Path):
        jsonl_file = tmp_path / "sample.jsonl"
        jsonl_file.write_text(
            '{"zolai": "pasian", "english": "God"}\n{"zolai": "gam", "english": "place"}\n',
            encoding="utf-8",
        )
        result = ingestor.ingest_jsonl(jsonl_file, source_type="dictionary", batch_id="b-2")
        assert result["imported"] == 2
        assert result["errors"] == 0

    def test_ingest_jsonl_invalid_line_stored_as_raw(self, ingestor: ZolaiIngestor, tmp_path: Path):
        jsonl_file = tmp_path / "bad.jsonl"
        jsonl_file.write_text("not json at all\n", encoding="utf-8")
        result = ingestor.ingest_jsonl(jsonl_file, source_type="text")
        # invalid JSON is stored as {"raw": ...} — still imported, counted as error
        assert result["imported"] == 1
        assert result["errors"] == 1

    def test_ingest_file(self, ingestor: ZolaiIngestor, tmp_path: Path):
        txt_file = tmp_path / "note.txt"
        txt_file.write_text("Ka dam hi.", encoding="utf-8")
        result = ingestor.ingest_file(txt_file, source_type="file")
        assert result["imported"] == 1
        assert result["errors"] == 0

    def test_ingest_file_missing(self, ingestor: ZolaiIngestor):
        result = ingestor.ingest_file("/nonexistent/path.txt", source_type="file")
        assert result["imported"] == 0
        assert result["errors"] == 1

    def test_ingest_wiki_dictionary_bible_sources(self, ingestor: ZolaiIngestor):
        wiki = ingestor.ingest_wiki_source("Genesis", batch_id="b-3")
        dict_ = ingestor.ingest_dictionary_source("pasian", batch_id="b-3")
        bible = ingestor.ingest_bible_source("gen_1_1", batch_id="b-3")
        for r in (wiki, dict_, bible):
            assert r["imported"] == 1
            assert r["errors"] == 0
        # source_type tagged differently; content differs per source
        assert wiki["content_hash"] != dict_["content_hash"]

    def test_content_hash_is_sha256(self, ingestor: ZolaiIngestor):
        result = ingestor.ingest_text("hello world")
        expected = hashlib.sha256(b"hello world").hexdigest()
        assert result["content_hash"] == expected


# ── analyzer ──────────────────────────────────────────────────────────


class TestZolaiAnalyzer:
    def test_analyze_returns_report_shape(self):
        analyzer = ZolaiAnalyzer()
        report = analyzer.analyze("Pasian in gam hi")
        assert report["text"] == "Pasian in gam hi"
        assert isinstance(report["word_count"], int)
        assert "timestamp" in report
        assert "zvs" in report
        assert "syllables" in report
        assert "pos" in report
        assert "morphology" in report
        assert "dictionary" in report
        assert "rag" in report
        assert "evidence_gated" in report
        assert "ok" in report

    def test_analyze_zvs_structure(self):
        analyzer = ZolaiAnalyzer()
        report = analyzer.analyze("Pasian in gam hi")
        zvs = report["zvs"]
        assert "is_compliant" in zvs
        assert "violations" in zvs
        assert "corrected_text" in zvs

    def test_analyze_empty_text(self):
        analyzer = ZolaiAnalyzer()
        report = analyzer.analyze("")
        assert report["word_count"] == 0
        assert isinstance(report, dict)


# ── provider exporter ─────────────────────────────────────────────────


class TestProviderExporter:
    def test_export_mcp_tools_shape(self):
        exporter = ProviderExporter()
        tools = exporter.export_mcp_tools()
        assert isinstance(tools, list)
        assert len(tools) == 5
        names = {t["name"] for t in tools}
        assert names == {
            "teaching_ingest",
            "teaching_analyze",
            "teaching_export",
            "teaching_artifacts",
            "teaching_status",
        }
        for tool in tools:
            assert TOOL_NAME_RE.match(tool["name"]), tool["name"]
            assert "parameters" in tool

    def test_export_function_schemas_all_providers(self):
        exporter = ProviderExporter()
        schemas = exporter.export_function_schemas()
        for provider in ("chatgpt", "gemini", "claude", "cursor", "vscode"):
            assert provider in schemas
            assert isinstance(schemas[provider], list)

    def test_export_system_prompt(self):
        exporter = ProviderExporter()
        for provider in ("chatgpt", "gemini", "claude", "cursor", "vscode"):
            prompt = exporter.export_system_prompt(provider)
            assert isinstance(prompt, str)
            assert len(prompt) > 0

    def test_export_all(self):
        exporter = ProviderExporter()
        all_ = exporter.export_all()
        assert "providers" in all_
        assert "mcp_tools" in all_
        assert "function_schemas" in all_
        assert "system_prompts" in all_

    def test_unknown_provider_raises(self):
        exporter = ProviderExporter()
        with pytest.raises(ValueError):
            exporter.export_system_prompt("not_a_provider")


# ── mcp bridge ────────────────────────────────────────────────────────


class TestTeachingToolSpecs:
    def test_spec_names_match_grammar(self):
        for spec in TEACHING_TOOL_SPECS:
            assert TOOL_NAME_RE.match(spec.name), spec.name

    def test_specs_and_native_defs(self):
        bridge = TeachingToolSpecs()
        specs = bridge.specs()
        natives = bridge.native_defs()
        assert len(specs) == 5
        assert len(natives) == 5
        for s in specs:
            assert "name" in s and "parameters" in s

    def test_handle_ingest_delegates(self, scratch_db: Path):
        bridge = TeachingToolSpecs()
        bridge.ingestor = ZolaiIngestor(db_path=str(scratch_db))
        result = bridge.handle("teaching_ingest", {"text": "Kum!", "source_type": "text"})
        assert result["ok"] is True
        assert result["data"]["imported"] == 1

    def test_handle_analyze_delegates(self):
        bridge = TeachingToolSpecs()
        result = bridge.handle("teaching_analyze", {"text": "Pasian in gam hi"})
        assert result["ok"] is True
        assert "zvs" in result["data"]

    def test_handle_export_delegates(self):
        bridge = TeachingToolSpecs()
        result = bridge.handle("teaching_export", {"provider": "chatgpt"})
        assert result["ok"] is True
        assert "system_prompt" in result["data"]

    def test_handle_status_delegates(self):
        bridge = TeachingToolSpecs()
        result = bridge.handle("teaching_status", {})
        assert result["ok"] is True
        assert "pipeline" in result["data"]

    def test_unknown_tool_reported_not_raised(self):
        bridge = TeachingToolSpecs()
        result = bridge.handle("nonexistent_tool", {})
        assert result["ok"] is False
        assert "error_code" in result


# ── orchestra hook (non-destructive) ──────────────────────────────────


class TestOrchestraHook:
    def test_check_teaching_output_is_read_only(self, scratch_db: Path):
        hook = OrchestraHook()
        hook.ingestor = ZolaiIngestor(db_path=str(scratch_db))
        report = hook.check_teaching_output()
        assert "timestamp" in report
        assert report["timestamp"]  # stamp() produced a value
        assert report["overall"] in ("ok", "degraded", "broken")
        assert "checks" in report
        assert "broken" in report
        assert "warnings" in report
        assert isinstance(report["broken"], list)
        assert isinstance(report["warnings"], list)

    def test_hook_never_writes_to_db(self, scratch_db: Path):
        """Non-destructive guarantee: row count unchanged after a check."""
        hook = OrchestraHook()
        hook.ingestor = ZolaiIngestor(db_path=str(scratch_db))
        conn = connect(str(scratch_db))
        before = conn.execute(f"SELECT COUNT(*) FROM {RAW_TABLE}").fetchone()[0]
        conn.close()
        hook.check_teaching_output()
        conn = connect(str(scratch_db))
        after = conn.execute(f"SELECT COUNT(*) FROM {RAW_TABLE}").fetchone()[0]
        conn.close()
        assert before == after


# ── fixtures ──────────────────────────────────────────────────────────


@pytest.fixture
def scratch_db_no_table(tmp_path: Path) -> Path:
    """A throwaway SQLite DB without the foundation_raw_corpus table."""
    db_file = tmp_path / "teaching_scratch_no_table.db"
    conn = connect(str(db_file))
    conn.execute("CREATE TABLE IF NOT EXISTS other_table (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    return db_file


# ── readiness check ───────────────────────────────────────────────────


class TestCheckReadiness:
    def test_check_readiness_ready_when_table_exists(
        self, ingestor: ZolaiIngestor, scratch_db: Path
    ):
        result = ingestor.check_readiness()
        assert result["ready"] is True
        assert result["table"] == RAW_TABLE
        assert "exists" in result["message"]

    def test_check_readiness_not_ready_when_table_missing(
        self, scratch_db_no_table: Path
    ):
        ingestor = ZolaiIngestor(db_path=str(scratch_db_no_table))
        result = ingestor.check_readiness()
        assert result["ready"] is False
        assert result["table"] == RAW_TABLE
        assert "missing" in result["message"]


# ── ingest readiness guard (router level) ─────────────────────────────


class TestIngestReadinessGuard:
    def _fake_ingestor(
        self,
        monkeypatch: pytest.MonkeyPatch,
        ready: bool,
        message: str,
        ingest_result: dict | None = None,
    ) -> None:
        """Replace ``ZolaiIngestor`` in the router module with a fake."""

        class FakeIngestor:
            def __init__(self, db_path: str | None = None) -> None:
                pass

            def check_readiness(self) -> dict[str, Any]:
                return {"ready": ready, "table": RAW_TABLE, "message": message}

            def ingest_text(
                self,
                text: str,
                *,
                source_type: str = "text",
                source_path: str | None = None,
                batch_id: str | None = None,
            ) -> dict[str, Any]:
                return ingest_result or {
                    "imported": 1,
                    "skipped": 0,
                    "errors": 0,
                    "content_hash": "x" * 64,
                }

        monkeypatch.setattr("zolai.api.teaching_router.ZolaiIngestor", FakeIngestor)

    def test_ingest_guard_rejects_when_table_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self._fake_ingestor(
            monkeypatch,
            ready=False,
            message="foundation_raw_corpus table is missing — create the raw layer before ingesting.",
        )
        req = IngestRequest(text="Pasian in gam hi")
        with pytest.raises(HTTPException) as exc:
            ingest(req)
        assert exc.value.status_code == 409
        assert "missing" in str(exc.value.detail).lower()

    def test_ingest_guard_allows_when_table_ready(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self._fake_ingestor(
            monkeypatch,
            ready=True,
            message="foundation_raw_corpus table exists — ingest is ready.",
            ingest_result={"imported": 1, "skipped": 0, "errors": 0, "content_hash": "abc"},
        )
        req = IngestRequest(text="Pasian in gam hi")
        result = ingest(req)
        assert result["status"] == "ok"
        assert result["data"]["imported"] == 1


# ── status readiness flag (mcp bridge) ────────────────────────────────


class TestStatusReadinessFlag:
    def _patch_connect(
        self, monkeypatch: pytest.MonkeyPatch, db_path: str
    ) -> None:
        """Route ``connect()`` calls inside the mcp bridge to a scratch DB."""
        from zolai.data.db import connect as real_connect

        def fake_connect(db_path_arg: str | None = None, **kwargs: Any):
            return real_connect(db_path, **kwargs)

        monkeypatch.setattr("zolai.data.db.connect", fake_connect)

    def test_status_reports_ready_when_table_exists(
        self, monkeypatch: pytest.MonkeyPatch, scratch_db: Path
    ):
        self._patch_connect(monkeypatch, str(scratch_db))
        bridge = TeachingToolSpecs()
        result = bridge.handle("teaching_status", {})
        assert result["ok"] is True
        assert result["data"]["ready"] is True

    def test_status_reports_not_ready_when_table_missing(
        self, monkeypatch: pytest.MonkeyPatch, scratch_db_no_table: Path
    ):
        self._patch_connect(monkeypatch, str(scratch_db_no_table))
        bridge = TeachingToolSpecs()
        result = bridge.handle("teaching_status", {})
        assert result["ok"] is True
        assert result["data"]["ready"] is False
