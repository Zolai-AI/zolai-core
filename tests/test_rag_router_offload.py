"""Every retriever call in the RAG router must leave the event loop.

core#24 fixed this for ``/monitor/health`` and the disease is still here: each
handler in :mod:`zolai.api.rag_router` is an ``async def`` that calls a
synchronous SQLite/numpy/model path directly, so one request freezes every
other in-flight request for its whole duration.

Measured on production (api.zolai.space, 2.4GB corpus, 269k vector rows):

- ``POST /api/v1/search`` with a multi-token query — **8.4s** steady state,
  **32s** on the first call, which pays the embedder load and the vector-index
  build;
- while one of those ran, ``GET /health`` timed out at 60s.

The probe below does not care what the retriever *returns*: it records which
thread the call started on, then raises. That keeps the test free of a corpus
dependency while still failing the exact bug — a handler that calls inline is
caught before it can freeze anything.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from zolai.api.rag_router import router as rag_router
from zolai.rag.retrieve import UnifiedRetriever

#: ``(method, path, json body, retriever method the route is expected to call)``.
PROBES: list[tuple[str, str, dict | None, str]] = [
    ("GET", "/api/v1/word/pasian", None, "query_word"),
    ("GET", "/api/v1/word/pasian/forms", None, "query_word_forms"),
    ("GET", "/api/v1/word/pasian/contexts", None, "query_word_contexts"),
    ("GET", "/api/v1/word/pasian/collocations", None, "query_word_collocations"),
    ("GET", "/api/v1/word/pasian/patterns", None, "query_word_patterns"),
    ("GET", "/api/v1/word/pasian/evidence", None, "query_word_evidence"),
    ("GET", "/api/v1/word/pasian/related", None, "related_words"),
    ("POST", "/api/v1/analyze/word", {"word": "pasian"}, "analyze_sentence"),
    ("POST", "/api/v1/analyze/sentence", {"text": "Pasian in leitung a piangsak hi."}, "analyze_sentence"),
    ("POST", "/api/v1/analyze/paragraph", {"text": "Pasian in leitung a piangsak hi."}, "analyze_paragraph"),
    ("POST", "/api/v1/search", {"query": "pasian is god", "limit": 10}, "search"),
    ("POST", "/api/v1/rag", {"question": "what is pasian?"}, "rag_query"),
    ("GET", "/api/v1/knowledge/version", None, "get_knowledge_version"),
    ("GET", "/api/v1/knowledge/statistics", None, "get_knowledge_statistics"),
]


@pytest.fixture()
def client() -> TestClient:
    """Mount only the router whose handler behavior this suite verifies.

    The full application also exposes an older dictionary-search POST at
    ``/api/v1/search``. FastAPI dispatches the first matching route, so using
    the full app would validate that route's ``q`` body before the RAG search
    handler could run. A router-only app preserves FastAPI request validation,
    dependency execution, dispatch, and exception handling while ensuring each
    probe reaches the intended RAG handler.
    """
    application = FastAPI()
    application.include_router(rag_router)
    return TestClient(application, raise_server_exceptions=False)


@pytest.mark.parametrize("method,path,body,attr", PROBES, ids=[p[3] + " " + p[1] for p in PROBES])
def test_retriever_work_runs_off_the_event_loop(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, method: str, path: str, body: dict | None, attr: str
) -> None:
    """The call must start on a worker thread: ``asyncio.get_running_loop()``
    raises there and succeeds on the loop thread."""
    seen: dict[str, str] = {}

    def probe(self, *args, **kwargs):  # noqa: ANN001
        try:
            asyncio.get_running_loop()
            seen["where"] = "inline"
        except RuntimeError:
            seen["where"] = "thread"
        raise RuntimeError("offload probe")

    monkeypatch.setattr(UnifiedRetriever, attr, probe)

    resp = client.request(method, path, json=body)

    assert resp.status_code == 500, (path, resp.text)
    assert seen.get("where") == "thread", f"{attr} ran on the event loop: {path}"
