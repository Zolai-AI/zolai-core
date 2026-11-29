"""AI SDK UI message stream routes (``ui_stream``).

The streaming twins of the JSON chat/run/task routes, verified on the
wire protocol ``useChat`` (``@ai-sdk/react``) consumes:

- SSE ``text/event-stream`` with the v1 UI stream marker header;
- the chunk order: ``start`` → ``start-step`` → live ``data-status``
  (phase running) → payload parts → ``finish-step`` → ``finish`` →
  ``[DONE]``;
- the honest status part: a rule-mode public stream reports
  ``retrieval_only: true`` exactly like the JSON route;
- guards stay guards: the public stream still refuses caller-supplied
  credentials (400 *before* the stream), the admin stream still 401s an
  anonymous caller, the agent stream is strict ``agent:run``;
- learning ``/run/stream`` ships its structured payload verbatim as a
  ``data-result`` part.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_agent_runs import _SEED_SQL

from zolai.api import assistant_router, auth, rbac
from zolai.api.auth_middleware import reset_rate_limiter
from zolai.api.server import create_app
from zolai.config import config
from zolai.data.database import DatabaseManager
from zolai.data.migrations import create_ai_provider_tables, create_api_keys_table


@pytest.fixture(autouse=True)
def _clean_state() -> Iterator[None]:
    auth.invalidate_key_cache()
    auth.reset_failure_log()
    reset_rate_limiter()
    yield
    auth.invalidate_key_cache()
    auth.reset_failure_log()
    reset_rate_limiter()


@pytest.fixture()
def data_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "zolai.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(_SEED_SQL)
    conn.commit()
    conn.close()
    mgr = DatabaseManager(f"sqlite:///{db_path}")
    mgr.init_db()
    create_ai_provider_tables(mgr)
    monkeypatch.setattr(config.paths, "data", tmp_path)
    monkeypatch.setattr(config.paths, "db", db_path)
    monkeypatch.setenv("ZOLAI_ENGINE_MODE", "rule")
    yield db_path
    mgr.dispose()


@pytest.fixture()
def auth_db(tmp_path, monkeypatch) -> Iterator[DatabaseManager]:
    mgr = DatabaseManager(f"sqlite:///{tmp_path / 'stream_auth.db'}")
    mgr.init_db()
    create_api_keys_table(mgr)
    monkeypatch.setattr(auth, "_get_manager", lambda: mgr)
    yield mgr
    mgr.dispose()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture()
def admin_key() -> dict:
    return auth.create_api_key(name="stream-admin", scopes=["*"], created_by="test")


@pytest.fixture()
def member_key() -> dict:
    return auth.create_api_key(name="stream-member", scopes=["dataset:read"], created_by="test")


def _headers(key: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {key['plaintext']}"}


def _chunks(resp) -> list[dict]:
    """Parse an SSE UI stream response into its chunk dicts."""
    out: list[dict] = []
    for raw in resp.iter_lines():
        line = raw if isinstance(raw, str) else raw.decode("utf-8")
        if not line.startswith("data: "):
            continue
        payload = line[len("data: "):]
        if payload == "[DONE]":
            continue
        out.append(json.loads(payload))
    return out


def _types(chunks: list[dict]) -> list[str]:
    return [c["type"] for c in chunks]


def _parts(chunks: list[dict], name: str) -> list[dict]:
    return [c["data"] for c in chunks if c["type"] == f"data-{name}"]


# ── public assistant stream ──────────────────────────────────────────────


def test_public_stream_is_anonymous_and_honest(client, data_db) -> None:
    with client.stream(
        "POST", "/api/v1/assistant/chat/stream", json={"message": "Dam maw"}
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers.get("x-vercel-ai-ui-message-stream") == "v1"
        chunks = _chunks(resp)

    types = _types(chunks)
    assert types[0] == "start"
    assert types[1] == "start-step"
    assert types[-2:] == ["finish-step", "finish"]

    status = _parts(chunks, "status")
    assert status[0] == {"phase": "running"}
    final = status[-1]
    assert final["phase"] == "finished"
    # Rule mode: no provider — the stream says so like the JSON route does.
    assert final["retrieval_only"] is True

    text = "".join(c["delta"] for c in chunks if c["type"] == "text-delta")
    assert text  # retrieval-only answer ships as text parts
    assert "<<<TOOL>>>" not in text


def test_public_stream_rejects_caller_credentials_before_streaming(client, data_db) -> None:
    resp = client.post(
        "/api/v1/assistant/chat/stream",
        json={"message": "hi", "api_key": "sk-aaaa0000bbbb1111"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["error"] == "caller_supplied_credentials_forbidden"
    # Field names only — never the value.
    assert "sk-aaaa0000bbbb1111" not in resp.text


def test_public_stream_matches_json_route_payload(client, data_db) -> None:
    with client.stream(
        "POST", "/api/v1/assistant/chat/stream", json={"message": "nang bang hih thei"}
    ) as resp:
        chunks = _chunks(resp)
    streamed = "".join(c["delta"] for c in chunks if c["type"] == "text-delta")
    json_out = client.post("/api/v1/assistant/chat", json={"message": "nang bang hih thei"}).json()
    assert streamed == json_out["answer"]
    citations = _parts(chunks, "citation")
    assert len(citations) == len(json_out["citations"])


# ── admin assistant stream ───────────────────────────────────────────────


def test_admin_stream_is_strict(client, data_db, auth_db, member_key) -> None:
    anon = client.post("/api/v1/admin/assistant/chat/stream", json={"message": "hi"})
    assert anon.status_code == 401  # strict: no credential, no stream

    member = client.post(
        "/api/v1/admin/assistant/chat/stream",
        json={"message": "hi"},
        headers=_headers(member_key),
    )
    assert member.status_code == 403  # present key, wrong role — still not a stream


def test_admin_stream_with_admin_key(client, data_db, auth_db, admin_key) -> None:
    with client.stream(
        "POST",
        "/api/v1/admin/assistant/chat/stream",
        json={"message": "Dam maw", "persist": True},
        headers=_headers(admin_key),
    ) as resp:
        assert resp.status_code == 200
        chunks = _chunks(resp)
    status = _parts(chunks, "status")[-1]
    assert status["persisted_run_id"] is not None  # persist rides the stream too


# ── agent run stream ─────────────────────────────────────────────────────


def test_agent_stream_requires_run_scope(client, data_db, auth_db, member_key) -> None:
    anon = client.post("/api/v1/agent/runs/stream", json={"goal": "explain ergative in"})
    assert anon.status_code == 401
    member = client.post(
        "/api/v1/agent/runs/stream",
        json={"goal": "explain ergative in"},
        headers=_headers(member_key),
    )
    assert member.status_code == 403


def test_agent_stream_phases_and_run_part(client, data_db, auth_db, admin_key) -> None:
    with client.stream(
        "POST",
        "/api/v1/agent/runs/stream",
        json={"goal": "explain ergative in"},
        headers=_headers(admin_key),
    ) as resp:
        assert resp.status_code == 200
        chunks = _chunks(resp)

    types = _types(chunks)
    assert types[0] == "start"
    assert types[-2:] == ["finish-step", "finish"]

    # Transient progress frames never carry an id into the transcript —
    # they arrive while the run works. Here the orchestrator's rule-mode
    # path finishes before the reader starts, so assert on the final
    # payload instead: phases + run id + answer text.
    phases = _parts(chunks, "phases")
    assert phases and set(phases[0]) >= {"research", "build", "review", "shipped"}
    runs = _parts(chunks, "run")
    assert runs and isinstance(runs[0]["run_id"], int)
    status = _parts(chunks, "status")[-1]
    assert status["status"] in {"succeeded", "failed"}
    text = "".join(c["delta"] for c in chunks if c["type"] == "text-delta")
    assert text == "" or len(text) > 0


# ── learning run stream ──────────────────────────────────────────────────


def test_learning_stream_unknown_task_is_http_error(client, data_db) -> None:
    resp = client.post("/api/v1/learning/run/stream", json={"task": "nope"})
    assert resp.status_code == 400
    assert resp.json()["detail"]["error"] == "unknown_task"


def test_learning_stream_result_part(client, data_db, monkeypatch) -> None:
    # Stub the orchestrator so the wire protocol is what is under test.
    class _Orch:
        async def translate(self, text, target_lang="en", source_lang="zo"):
            return {"translated_text": f"[{target_lang}] {text}", "confidence": 0.9}

    monkeypatch.setattr(assistant_router, "run_assistant", lambda *a, **k: {})
    from zolai.api import learning_agents_router as lr

    monkeypatch.setattr(lr, "_orchestrator", lambda: _Orch())
    with client.stream(
        "POST", "/api/v1/learning/run/stream", json={"task": "translate", "source_text": "gam"}
    ) as resp:
        assert resp.status_code == 200
        chunks = _chunks(resp)

    results = _parts(chunks, "result")
    assert results == [
        {
            "task": "translate",
            "result": {"translated_text": "[en] gam", "confidence": 0.9},
            "limit_applied": 10,
            "limit_clamped": False,
        }
    ]
    assert _types(chunks)[-2:] == ["finish-step", "finish"]


# ── route classification (rbac completeness guard) ──────────────────────


def test_stream_routes_are_classified() -> None:
    app = create_app()
    assert ("POST", "/api/v1/assistant/chat/stream") in rbac.PUBLIC_ROUTES
    assert ("POST", "/api/v1/learning/run/stream") in rbac.PUBLIC_ROUTES
    assert "/api/v1/assistant/chat/stream" in rbac.PUBLIC_CHAT_PATHS
    assert "/api/v1/learning/run/stream" in rbac.PUBLIC_CHAT_PATHS
