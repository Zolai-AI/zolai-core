"""TTS registry tests — migration, audit, RBAC, plain-scalar API, publish gate.

Covers the signed-off BUILD contract:

- ``create_tts_tables`` DDL: additive ``IF NOT EXISTS``, idempotent, wired into
  ``run_all_migrations`` (not ``apply_migrations``);
- writes go through ``DatabaseManager.bulk_upsert`` and land in
  ``data_audit_log``;
- ``GET /api/v1/tts/*``: anon **401** under enforce · member **200** · unknown
  ``voice_key`` **404** · unreachable DB **503** · plain JSON scalars only
  (no internal enums) · synthesis is the sole write route · no publish route exists;
- ``legal_status != 'verified'`` reports ``publishable: false`` (gate blocked).
"""

from __future__ import annotations

import asyncio
import importlib
import inspect as pyinspect
import io
import multiprocessing
import sys
import tempfile
import threading
import wave
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from zolai.api import auth
from zolai.api import tts as tts_api
from zolai.api import tts_router as synthesis_api
from zolai.api.rbac import classify_route
from zolai.api.server import create_app
from zolai.data.database import DatabaseManager
from zolai.data.migrations import (
    TTS_GENERATIONS_DDL,
    TTS_VOICES_DDL,
    create_data_audit_log_table,
    create_tts_tables,
    run_all_migrations,
)

EXPECTED_VOICE_COLUMNS = {
    "id", "voice_key", "provider", "provider_voice_id", "style_default",
    "is_active", "legal_status", "legal_notes", "created_at", "updated_at",
}
EXPECTED_GENERATION_COLUMNS = {
    "id", "voice_id", "batch_id", "input_sha256", "source_ref", "model",
    "api_version", "style", "manifest_path", "created_at",
}


def _wav_bytes() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(b"\x00\x00" * 160)
    return output.getvalue()


def _run_independent_cache_writer(
    request: synthesis_api.SynthesisRequest,
    destination: Path,
    voice_path: Path,
    wav_bytes: bytes,
    replace_barrier: Any,
    result_connection: Any,
) -> None:
    """Run one uncoordinated cache writer in an isolated process."""
    real_replace = synthesis_api.os.replace
    real_get_ident = synthesis_api.threading.get_ident
    replace_source: Path | None = None

    def synchronized_replace(source, target) -> None:
        nonlocal replace_source
        replace_source = Path(source)
        synthesis_api.threading.get_ident = real_get_ident
        replace_barrier.wait(timeout=5)
        real_replace(source, target)

    synthesis_api._cache_lock = lambda _key: threading.Lock()
    synthesis_api.synthesize_mms = lambda **_kwargs: wav_bytes
    synthesis_api.threading.get_ident = lambda: 1
    synthesis_api.os.replace = synchronized_replace
    try:
        duration = synthesis_api._synthesize_cached(request, destination, voice_path)
    except Exception as exc:
        result_connection.send(("error", type(exc).__name__, str(exc)))
    else:
        result_connection.send(("ok", duration, str(replace_source)))
    finally:
        result_connection.close()


class TestSynthesisCache:
    def test_backend_failure_returns_safe_error_envelope(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        raw_error = "model exploded at /srv/private/mms-weights"
        monkeypatch.setattr(synthesis_api, "TTS_AUDIO_DIR", tmp_path)

        def fail(**_kwargs) -> bytes:
            raise RuntimeError(raw_error)

        monkeypatch.setattr(synthesis_api, "synthesize_mms", fail)
        app = FastAPI()
        app.include_router(synthesis_api.router, prefix="/api/v1")
        response = TestClient(app, raise_server_exceptions=False).post(
            "/api/v1/tts/synthesize",
            json={"text": "Pasian", "language": "ctd"},
        )

        assert response.status_code == 500
        assert response.json() == {
            "detail": {
                "error": "synthesis_failed",
                "message": "Speech synthesis failed. Retry in a few seconds.",
            }
        }
        assert raw_error not in response.text
        assert raw_error in caplog.text
        assert "Traceback" in caplog.text

    def test_only_synthesis_is_an_async_tts_endpoint(self) -> None:
        routes = {
            route.endpoint.__name__: route.endpoint
            for route in synthesis_api.router.routes
            if isinstance(route, APIRoute)
        }

        assert pyinspect.iscoroutinefunction(routes.pop("synthesize"))
        assert routes
        assert all(not pyinspect.iscoroutinefunction(endpoint) for endpoint in routes.values())

    def test_cache_hit_skips_inference(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(synthesis_api, "TTS_AUDIO_DIR", tmp_path)
        calls = 0

        def fake_synthesis(**_kwargs) -> bytes:
            nonlocal calls
            calls += 1
            return _wav_bytes()

        monkeypatch.setattr(synthesis_api, "synthesize_mms", fake_synthesis)
        request = synthesis_api.SynthesisRequest(text="Pasian", language="ctd")

        first = asyncio.run(synthesis_api.synthesize(request))
        second = asyncio.run(synthesis_api.synthesize(request))

        assert calls == 1
        assert first.audio_url == second.audio_url
        assert first.duration_seconds and first.duration_seconds > 0

    def test_concurrent_identical_requests_synthesize_once(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(synthesis_api, "TTS_AUDIO_DIR", tmp_path)
        calls = 0

        def fake_synthesis(**_kwargs) -> bytes:
            nonlocal calls
            calls += 1
            return _wav_bytes()

        monkeypatch.setattr(synthesis_api, "synthesize_mms", fake_synthesis)
        request = synthesis_api.SynthesisRequest(text="Topa", language="ctd")

        async def run_pair():
            return await asyncio.gather(
                synthesis_api.synthesize(request), synthesis_api.synthesize(request)
            )

        responses = asyncio.run(run_pair())
        assert calls == 1
        assert responses[0].audio_url == responses[1].audio_url

    def test_independent_writers_use_distinct_atomic_temp_files(self, tmp_path) -> None:
        destination = tmp_path / "tts-shared.wav"
        request = synthesis_api.SynthesisRequest(text="Topa", language="ctd")
        context = multiprocessing.get_context("spawn")
        replace_barrier = context.Barrier(2)
        pipes = [context.Pipe(duplex=False) for _ in range(2)]
        processes = [
            context.Process(
                target=_run_independent_cache_writer,
                args=(
                    request,
                    destination,
                    tmp_path / "missing.onnx",
                    _wav_bytes(),
                    replace_barrier,
                    sender,
                ),
            )
            for _, sender in pipes
        ]
        started_processes = []
        try:
            for process in processes:
                process.start()
                started_processes.append(process)
            for _, sender in pipes:
                sender.close()
            for process in started_processes:
                process.join(timeout=30)

            assert all(receiver.poll(2) for receiver, _ in pipes)
            outcomes = [receiver.recv() for receiver, _ in pipes]
            assert all(process.exitcode == 0 for process in started_processes)
            assert all(outcome[0] == "ok" for outcome in outcomes), outcomes
            assert all(outcome[1] > 0 for outcome in outcomes)
            replaced_sources = [Path(outcome[2]) for outcome in outcomes]
            assert len(set(replaced_sources)) == 2
            assert all(path.parent == tmp_path for path in replaced_sources)
            assert destination.stat().st_size > 0
            with wave.open(str(destination), "rb") as wav:
                assert wav.getnframes() == 160
                assert wav.getframerate() == 16_000
            assert list(tmp_path.glob(".*.tmp")) == []
        finally:
            for process in started_processes:
                if process.is_alive():
                    try:
                        process.terminate()
                    except (OSError, ValueError):
                        pass
                    process.join(timeout=5)
                if process.is_alive():
                    try:
                        process.kill()
                    except (OSError, ValueError):
                        pass
                    process.join(timeout=5)

            live_processes = [
                process.name for process in started_processes if process.is_alive()
            ]
            for receiver, sender in pipes:
                for connection in (receiver, sender):
                    try:
                        connection.close()
                    except OSError:
                        pass
            for process in started_processes:
                if not process.is_alive():
                    try:
                        process.close()
                    except (OSError, ValueError):
                        pass
            assert not live_processes, (
                f"cache-writer processes survived cleanup: {live_processes}"
            )

    def test_failure_leaves_no_valid_cache(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(synthesis_api, "TTS_AUDIO_DIR", tmp_path)

        def fail(**_kwargs) -> bytes:
            raise RuntimeError("inference failed")

        monkeypatch.setattr(synthesis_api, "synthesize_mms", fail)
        request = synthesis_api.SynthesisRequest(text="Gam", language="ctd")

        with pytest.raises(HTTPException):
            asyncio.run(synthesis_api.synthesize(request))

        assert list(tmp_path.glob("*.wav")) == []
        assert list(tmp_path.glob("*.tmp")) == []

    def test_cached_output_is_playable_wav(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(synthesis_api, "TTS_AUDIO_DIR", tmp_path)
        monkeypatch.setattr(synthesis_api, "synthesize_mms", lambda **_kwargs: _wav_bytes())

        asyncio.run(
            synthesis_api.synthesize(
                synthesis_api.SynthesisRequest(text="Thupha", language="ctd")
            )
        )
        cached = next(tmp_path.glob("*.wav"))
        with wave.open(str(cached), "rb") as wav:
            assert wav.getnframes() == 160
            assert wav.getframerate() == 16_000


def test_mms_configured_model_is_reused(monkeypatch, request) -> None:
    # The base test environment deliberately omits the optional ML extra. Stub
    # imports so this unit test exercises process-level cache ownership without
    # downloading a model or requiring torch.
    torch = ModuleType("torch")
    torch.no_grad = lambda: None
    transformers = ModuleType("transformers")
    transformers.AutoProcessor = object
    models = ModuleType("transformers.models")
    vits = ModuleType("transformers.models.vits")
    modeling = ModuleType("transformers.models.vits.modeling_vits")
    modeling.VitsModel = object
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setitem(sys.modules, "transformers.models", models)
    monkeypatch.setitem(sys.modules, "transformers.models.vits", vits)
    monkeypatch.setitem(sys.modules, "transformers.models.vits.modeling_vits", modeling)
    module_name = "zolai.api.tts_backend.mms_tts"
    previous_module = sys.modules.pop(module_name, None)

    def restore_module() -> None:
        sys.modules.pop(module_name, None)
        if previous_module is not None:
            sys.modules[module_name] = previous_module

    request.addfinalizer(restore_module)
    module = importlib.import_module(module_name)
    module._VOICE_CACHE.clear()
    created = 0

    class FakeVoice:
        def __init__(self, _model_name: str):
            nonlocal created
            created += 1

        def synthesize(self, **_kwargs) -> bytes:
            return _wav_bytes()

    monkeypatch.setattr(module, "MMSVoice", FakeVoice)
    module.synthesize_mms("one", model_name="facebook/mms-tts-ctd")
    module.synthesize_mms("two", model_name="facebook/mms-tts-ctd")
    assert created == 1


@pytest.fixture()
def tmp_db() -> Iterator[DatabaseManager]:
    """Fresh, initialized SQLite store (no TTS tables yet)."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        db_path = handle.name
    mgr = DatabaseManager(f"sqlite:///{db_path}")
    mgr.init_db()
    yield mgr
    mgr.dispose()
    Path(db_path).unlink(missing_ok=True)


def _tables(mgr: DatabaseManager) -> set[str]:
    return set(inspect(mgr.engine).get_table_names())


def _columns(mgr: DatabaseManager, table: str) -> set[str]:
    return {c["name"] for c in inspect(mgr.engine).get_columns(table)}


def _seed_voice(mgr: DatabaseManager, *, key: str = "seed-voice-1",
                provider: str = "openrouter",
                legal_status: str = "unverified") -> None:
    """Write a voice row through ``bulk_upsert`` (the audited write path)."""
    mgr.bulk_upsert(
        "tts_voices",
        [{
            "voice_key": key,
            "provider": provider,
            "provider_voice_id": "heygen-default-1",
            "style_default": "narration",
            "is_active": 1,
            "legal_status": legal_status,
            "legal_notes": None,
        }],
        conflict_columns=["voice_key"],
        user="tts-test",
    )


# ---------------------------------------------------------------------------
# Migration: DDL shape, idempotence, wiring
# ---------------------------------------------------------------------------


class TestTtsMigration:
    def test_creates_both_tables_and_indexes(self, tmp_db: DatabaseManager) -> None:
        assert "tts_voices" not in _tables(tmp_db)

        result = create_tts_tables(tmp_db)

        assert result["errors"] == []
        assert set(result["created"]) == {"tts_voices", "tts_generations"}
        tables = _tables(tmp_db)
        assert {"tts_voices", "tts_generations"} <= tables
        index_names = set()
        for table in ("tts_voices", "tts_generations"):
            index_names |= {ix["name"] for ix in inspect(tmp_db.engine).get_indexes(table)}
        assert "ix_tts_generations_batch" in index_names
        assert "ix_tts_voices_provider" in index_names

    def test_schema_matches_contract(self, tmp_db: DatabaseManager) -> None:
        create_tts_tables(tmp_db)
        assert _columns(tmp_db, "tts_voices") == EXPECTED_VOICE_COLUMNS
        assert _columns(tmp_db, "tts_generations") == EXPECTED_GENERATION_COLUMNS
        # legal_status NOT NULL default 'unverified' — publish gate input.
        with tmp_db.engine.connect() as conn:
            row = conn.execute(text("PRAGMA table_info(tts_voices)")).fetchall()
        by_name = {r.name: r for r in row}
        assert by_name["legal_status"].notnull == 1
        assert by_name["voice_key"].notnull == 1
        # owner/license/consent_ref live in the tracked manifest ONLY.
        assert "owner" not in by_name
        assert "license" not in by_name
        assert "consent_ref" not in by_name

    def test_generation_references_voice(self, tmp_db: DatabaseManager) -> None:
        create_tts_tables(tmp_db)
        with tmp_db.engine.connect() as conn:
            with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
                conn.execute(text(
                    "INSERT INTO tts_generations "
                    "(voice_id, batch_id, input_sha256, model) "
                    "VALUES (999, 'orphan', 'orphan', 'test')"
                ))

    def test_second_run_skips_without_rebuilding(self, tmp_db: DatabaseManager) -> None:
        first = create_tts_tables(tmp_db)
        assert set(first["created"]) == {"tts_voices", "tts_generations"}
        _seed_voice(tmp_db)

        second = create_tts_tables(tmp_db)

        assert second["created"] == []
        assert second["errors"] == []
        assert "tts_voices (already exists)" in second["skipped"]
        assert "tts_generations (already exists)" in second["skipped"]
        with tmp_db.engine.connect() as conn:
            kept = conn.execute(text("SELECT voice_key FROM tts_voices")).fetchall()
        assert [r.voice_key for r in kept] == ["seed-voice-1"]  # rows survive

    def test_ddl_is_create_if_not_exists_additive(self) -> None:
        assert "CREATE TABLE IF NOT EXISTS tts_voices" in TTS_VOICES_DDL
        assert "CREATE TABLE IF NOT EXISTS tts_generations" in TTS_GENERATIONS_DDL
        assert "DROP" not in TTS_VOICES_DDL.upper().replace("DROPPED", "")
        assert "DROP" not in TTS_GENERATIONS_DDL.upper().replace("DROPPED", "")

    def test_run_all_migrations_wiring(self, tmp_db: DatabaseManager) -> None:
        result = run_all_migrations(tmp_db)

        assert "tts_tables" in result
        assert result["tts_tables"]["errors"] == []
        assert {"tts_voices", "tts_generations"} <= _tables(tmp_db)

        # Whole-set idempotence: second full pass stays green.
        again = run_all_migrations(tmp_db)
        assert again["tts_tables"]["errors"] == []
        assert again["tts_tables"]["created"] == []


# ---------------------------------------------------------------------------
# Writes via bulk_upsert ⇒ data_audit_log
# ---------------------------------------------------------------------------


class TestBulkUpsertAudit:
    def test_insert_and_update_are_audit_logged(self, tmp_db: DatabaseManager) -> None:
        create_tts_tables(tmp_db)
        create_data_audit_log_table(tmp_db)

        first = tmp_db.bulk_upsert(
            "tts_voices",
            [{
                "voice_key": "seed-voice-1", "provider": "openrouter",
                "provider_voice_id": "heygen-default-1", "is_active": 1,
                "legal_status": "unverified",
            }],
            conflict_columns=["voice_key"],
            user="tts-test",
        )
        assert first == {"inserted": 1, "updated": 0, "errors": 0}

        second = tmp_db.bulk_upsert(
            "tts_voices",
            [{
                "voice_key": "seed-voice-1", "provider": "openrouter",
                "provider_voice_id": "heygen-default-1", "is_active": 1,
                "legal_status": "verified",
            }],
            conflict_columns=["voice_key"],
            user="tts-test",
        )
        assert second == {"inserted": 0, "updated": 1, "errors": 0}

        with tmp_db.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT field, reason FROM data_audit_log "
                    "WHERE table_name = 'tts_voices' ORDER BY id"
                )
            ).fetchall()
        assert [r.field for r in rows] == ["bulk_upsert_insert", "bulk_upsert_update"]
        assert all(r.reason == "bulk_upsert:tts-test" for r in rows)

        # Only one row exists (upsert, not duplicate insert).
        with tmp_db.engine.connect() as conn:
            count = conn.execute(text("SELECT count(*) FROM tts_voices")).scalar()
        assert count == 1

    def test_generations_write_is_audit_logged(self, tmp_db: DatabaseManager) -> None:
        create_tts_tables(tmp_db)
        create_data_audit_log_table(tmp_db)
        _seed_voice(tmp_db)
        with tmp_db.engine.connect() as conn:
            voice_id = conn.execute(
                text("SELECT id FROM tts_voices WHERE voice_key = 'seed-voice-1'")
            ).scalar_one()

        result = tmp_db.bulk_upsert(
            "tts_generations",
            [{
                "voice_id": voice_id, "batch_id": "batch-001",
                "input_sha256": "abc123", "model": "heygen/heygen-voice-1-turbo:free",
                "manifest_path": "manifests/batch-001.json",
            }],
            conflict_columns=["batch_id", "input_sha256"],
            user="tts-test",
        )
        assert result == {"inserted": 1, "updated": 0, "errors": 0}
        with tmp_db.engine.connect() as conn:
            field = conn.execute(
                text(
                    "SELECT field FROM data_audit_log "
                    "WHERE table_name = 'tts_generations'"
                )
            ).scalar_one()
        assert field == "bulk_upsert_insert"


# ---------------------------------------------------------------------------
# API: RBAC, 404, 503, plain scalars, no write route, publish gate
# ---------------------------------------------------------------------------


@pytest.fixture()
def auth_db(tmp_path, monkeypatch) -> Iterator[DatabaseManager]:
    """Throwaway key store wired into the auth service (singleton seam)."""
    mgr = DatabaseManager(f"sqlite:///{tmp_path / 'auth.db'}")
    mgr.init_db()
    from zolai.data.migrations import create_api_keys_table

    create_api_keys_table(mgr)
    monkeypatch.setattr(auth, "_get_manager", lambda: mgr)
    yield mgr
    mgr.dispose()


@pytest.fixture()
def tts_client(tmp_db, auth_db, monkeypatch) -> TestClient:
    """App (no lifespan) with TTS tables + a seeded voice on throwaway stores."""
    create_tts_tables(tmp_db)
    _seed_voice(tmp_db)
    monkeypatch.setattr(tts_api, "_get_manager", lambda: tmp_db)
    return TestClient(create_app())


def _member_headers(auth_db: DatabaseManager) -> dict[str, str]:
    key = auth.create_api_key(
        name="tts-member", scopes=["dataset:read"], created_by="test"
    )
    return {"X-API-Key": key["plaintext"]}


class TestRbac:
    def test_anonymous_is_401_under_enforce(self, tts_client: TestClient,
                                            monkeypatch) -> None:
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
        for path in ("/api/v1/tts/voices", "/api/v1/tts/voices/seed-voice-1",
                     "/api/v1/tts/generations"):
            resp = tts_client.get(path)
            assert resp.status_code == 401, (path, resp.status_code, resp.text[:200])

    def test_member_is_200(self, tts_client: TestClient, auth_db, monkeypatch) -> None:
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
        headers = _member_headers(auth_db)
        resp = tts_client.get("/api/v1/tts/voices", headers=headers)
        assert resp.status_code == 200, resp.text[:300]
        body = resp.json()
        assert body["count"] == 1
        assert body["voices"][0]["voice_key"] == "seed-voice-1"

    def test_route_class_is_member_not_unclassified(self) -> None:
        for path in ("/api/v1/tts/voices", "/api/v1/tts/voices/x",
                     "/api/v1/tts/generations"):
            assert classify_route("GET", path) == "member", path


class TestVoiceEndpoint:
    def test_unknown_voice_key_is_404(self, tts_client: TestClient, auth_db,
                                      monkeypatch) -> None:
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
        resp = tts_client.get(
            "/api/v1/tts/voices/does-not-exist", headers=_member_headers(auth_db)
        )
        assert resp.status_code == 404
        detail = resp.json()["detail"]
        assert detail["error"] == "not_found"
        assert detail["voice_key"] == "does-not-exist"

    def test_db_unreachable_is_503(self, tts_client: TestClient, auth_db,
                                   monkeypatch) -> None:
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")

        def boom() -> None:
            raise RuntimeError("database is gone")

        monkeypatch.setattr(tts_api, "_get_manager", boom)
        resp = tts_client.get(
            "/api/v1/tts/voices", headers=_member_headers(auth_db)
        )
        assert resp.status_code == 503
        assert resp.json()["detail"]["reason"] == "database_unreachable"

    def test_voice_detail_publishable_false_for_unverified(
        self, tts_client: TestClient, auth_db, monkeypatch
    ) -> None:
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
        resp = tts_client.get(
            "/api/v1/tts/voices/seed-voice-1", headers=_member_headers(auth_db)
        )
        assert resp.status_code == 200
        voice = resp.json()["voice"]
        assert voice["legal_status"] == "unverified"
        assert voice["publishable"] is False  # free-tier terms unverified ⇒ blocked

    def test_verified_voice_reports_publishable(
        self, tts_client: TestClient, auth_db, monkeypatch, tmp_db
    ) -> None:
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
        _seed_voice(tmp_db, key="verified-voice", legal_status="verified")
        resp = tts_client.get(
            "/api/v1/tts/voices/verified-voice", headers=_member_headers(auth_db)
        )
        assert resp.status_code == 200
        assert resp.json()["voice"]["publishable"] is True


class TestPlainScalarsAndReadOnly:
    def test_no_internal_enums_in_payload(self, tts_client: TestClient, auth_db,
                                          monkeypatch) -> None:
        """Every value is a JSON primitive — no enum objects, no reprs."""
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
        headers = _member_headers(auth_db)

        def check(value: object, depth: int = 0) -> None:
            assert depth < 10, "payload too deep"
            if isinstance(value, dict):
                for key, val in value.items():
                    assert isinstance(key, str)
                    check(val, depth + 1)
            elif isinstance(value, list):
                for val in value:
                    check(val, depth + 1)
            else:
                assert value is None or isinstance(value, (str, int, float, bool)), (
                    f"non-scalar in payload: {type(value)!r}"
                )

        for path in ("/api/v1/tts/voices", "/api/v1/tts/voices/seed-voice-1",
                     "/api/v1/tts/generations"):
            resp = tts_client.get(path, headers=headers)
            assert resp.status_code == 200, (path, resp.text[:200])
            check(resp.json())

    def test_synthesis_is_only_write_route(self, tts_client: TestClient, auth_db,
                                           monkeypatch) -> None:
        """The public synthesis API is POST; registry and logs stay read-only."""
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
        headers = _member_headers(auth_db)
        spec = tts_client.app.openapi()
        tts_paths = {p: ops for p, ops in spec["paths"].items()
                     if p.startswith("/api/v1/tts")}
        assert tts_paths, "expected /api/v1/tts routes"
        for path, ops in tts_paths.items():
            methods = {m.upper() for m in ops}
            expected = {"POST"} if path == "/api/v1/tts/synthesize" else {"GET"}
            assert methods == expected, (path, methods)
        # And a probe of the obvious publish verb answers method-not-allowed/404.
        for method in ("post", "put", "delete"):
            resp = getattr(tts_client, method)(
                "/api/v1/tts/voices/seed-voice-1/publish", headers=headers
            )
            assert resp.status_code in (404, 405), (method, resp.status_code)

    def test_generations_endpoint_reads_log(self, tts_client: TestClient, auth_db,
                                            monkeypatch, tmp_db) -> None:
        monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
        _seed_voice(tmp_db)
        with tmp_db.engine.connect() as conn:
            voice_id = conn.execute(
                text("SELECT id FROM tts_voices WHERE voice_key='seed-voice-1'")
            ).scalar_one()
        tmp_db.bulk_upsert(
            "tts_generations",
            [{"voice_id": voice_id, "batch_id": "b-9", "input_sha256": "d",
              "model": "heygen/heygen-voice-1-turbo:free"}],
            conflict_columns=["batch_id", "input_sha256"],
            user="tts-test",
        )
        resp = tts_client.get(
            "/api/v1/tts/generations", params={"batch_id": "b-9"},
            headers=_member_headers(auth_db),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        assert body["generations"][0]["batch_id"] == "b-9"
        assert body["generations"][0]["model"] == "heygen/heygen-voice-1-turbo:free"
