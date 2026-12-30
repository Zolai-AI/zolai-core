"""Frozen H-016/H-017 public API and tool-scope contracts."""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from zolai.agent.tools.registry import ANONYMOUS_TOOLS, PUBLIC_TOOLS
from zolai.api import admin_router, auth, dictionary_router, rag_router, search_router, stt_router
from zolai.api.admin_router import AdminDictionaryPatch
from zolai.api.errors import provider_error_code
from zolai.api.server import create_app


@pytest.fixture()
def manager(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'core-p0.db'}")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE dictionary (
                id INTEGER PRIMARY KEY, zolai TEXT, english TEXT,
                english_clean TEXT, myanmar TEXT, pos TEXT,
                pos_canonical TEXT, ipa TEXT, review_status TEXT,
                source TEXT, confidence REAL, updated_at TEXT
            )
        """))
        conn.execute(text("""
            INSERT INTO dictionary
                (id, zolai, english, english_clean, review_status, source)
            VALUES
                (1, 'pasian', 'God', 'God', 'verified', 'test'),
                (2, 'itna', 'love', 'love', 'verified', 'test')
        """))
        conn.execute(text("""
            CREATE TABLE pos_entries (
                id INTEGER PRIMARY KEY, tag TEXT, label TEXT, description TEXT,
                zvs_example TEXT, example_gloss TEXT, active INTEGER,
                created_at TEXT, updated_at TEXT
            )
        """))
        conn.execute(text("""
            INSERT INTO pos_entries (id, tag, label, active)
            VALUES (1, 'n', 'Noun', 1)
        """))
        conn.execute(text("""
            CREATE TABLE data_audit_log (
                id INTEGER PRIMARY KEY, table_name TEXT, row_id INTEGER,
                field TEXT, old_value TEXT, new_value TEXT,
                changed_at TEXT, reason TEXT
            )
        """))
    yield SimpleNamespace(engine=engine)
    engine.dispose()


def test_full_app_has_no_duplicate_method_path_registration() -> None:
    pairs = [
        (method, route.path)
        for route in create_app().routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
        if method not in {"HEAD", "OPTIONS"}
    ]
    assert [pair for pair, count in Counter(pairs).items() if count > 1] == []


def test_lexical_and_semantic_search_keep_distinct_frozen_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Retriever:
        def search(self, query, limit, source_filter):  # noqa: ANN001
            assert (query, limit, source_filter) == ("pasian", 3, ["dictionary"])
            return [SimpleNamespace(id="dictionary:pasian", text="pasian", score=1.0)]

    monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
    app = create_app()
    app.dependency_overrides[rag_router.get_retriever] = Retriever
    client = TestClient(app)

    semantic = client.post(
        "/api/v1/retrieval/search",
        json={"query": "pasian", "limit": 3, "source_filter": ["dictionary"]},
    )
    assert semantic.status_code == 200
    assert semantic.json() == {
        "query": "pasian",
        "results": [{"id": "dictionary:pasian", "text": "pasian", "score": 1.0}],
    }
    assert client.post("/api/v1/search", json={"query": "pasian"}).status_code == 422
    assert client.get("/api/v1/search").status_code == 422


def test_dictionary_both_uses_zolai_or_english_for_count_and_rows(
    manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dictionary_router, "get_manager", lambda: manager)
    monkeypatch.setattr(search_router, "get_manager", lambda: manager)

    dictionary = dictionary_router.dictionary_search("pasian", "both", 20, 0)
    assert dictionary.total == 1
    assert [item.zolai for item in dictionary.items] == ["pasian"]
    english = search_router._search("love", "both", 20, 0)
    assert english.total == 1
    assert [item.zolai for item in english.items] == ["itna"]


def test_public_pos_and_stt_are_anonymous_under_enforce_and_truthful(
    manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
    monkeypatch.setattr(admin_router, "get_manager", lambda: manager)
    monkeypatch.setattr(stt_router, "get_stt_backend", lambda: None)
    client = TestClient(create_app())

    pos = client.get("/api/v1/pos")
    assert pos.status_code == 200
    assert pos.json()[0]["tag"] == "n"
    languages = client.get("/api/v1/stt/languages")
    assert languages.status_code == 200
    assert languages.json()["service_available"] is False
    transcribe = client.post(
        "/api/v1/stt/transcribe",
        files={"audio": ("sample.wav", b"RIFF", "audio/wav")},
        data={"language": "ctd"},
    )
    assert transcribe.status_code == 200
    assert transcribe.json()["service_available"] is False


def test_public_route_rejects_a_presented_invalid_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZOLAI_API_AUTH", "enforce")
    monkeypatch.setattr(auth, "resolve_key", lambda _token: None)
    response = TestClient(create_app()).get(
        "/api/v1/stt/languages", headers={"X-API-Key": "zolai_sk_invalid"}
    )
    assert response.status_code == 401
    assert response.json()["detail"]["reason"] == "invalid_api_key"


def test_admin_dictionary_patch_is_typed_empty_safe_audited_and_zvs_guarded(
    manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(admin_router, "get_manager", lambda: manager)
    with pytest.raises(ValidationError):
        AdminDictionaryPatch.model_validate({"not_a_column": "value"})
    with pytest.raises(Exception) as empty:
        admin_router.admin_dictionary_update(1, AdminDictionaryPatch(), {})
    assert getattr(empty.value, "status_code", None) == 400

    result = admin_router.admin_dictionary_update(
        1, AdminDictionaryPatch(english="Creator"), {}
    )
    assert result["success"] is True
    with manager.engine.connect() as conn:
        assert conn.execute(text("SELECT english FROM dictionary WHERE id=1")).scalar_one() == "Creator"
        assert conn.execute(text("SELECT reason FROM data_audit_log")).scalar_one() == "admin_dictionary_update"

    with pytest.raises(Exception) as invalid:
        admin_router.admin_dictionary_update(
            1, AdminDictionaryPatch(zolai="Pathian"), {}
        )
    assert getattr(invalid.value, "status_code", None) == 422


@pytest.mark.parametrize("payload", [{"zolai": None}, {"english": None}])
def test_admin_dictionary_patch_rejects_null_before_data_or_audit_changes(
    manager, monkeypatch: pytest.MonkeyPatch, payload: dict[str, None]
) -> None:
    monkeypatch.setenv("ZOLAI_API_AUTH", "off")
    monkeypatch.setattr(admin_router, "get_manager", lambda: manager)
    response = TestClient(create_app()).patch("/api/v1/admin/dictionary/1", json=payload)
    assert response.status_code == 422
    with manager.engine.connect() as conn:
        row = conn.execute(text("SELECT zolai, english FROM dictionary WHERE id=1")).one()
        assert tuple(row) == ("pasian", "God")
        assert conn.execute(text("SELECT COUNT(*) FROM data_audit_log")).scalar_one() == 0


def test_public_and_anonymous_tools_are_the_same_read_only_baseline() -> None:
    assert PUBLIC_TOOLS is ANONYMOUS_TOOLS
    assert all(not name.endswith(("_add", "_update", "_delete", "_create")) for name in PUBLIC_TOOLS)
    assert {
        "rag_search",
        "dictionary_lookup",
        "word_evidence",
        "verse_lookup",
        "grammar_check",
        "dictionary_search",
        "sentences_check",
        "zolai_to_ipa",
        "ipa_to_zolai",
        "ipa_round_trip",
        "pos_list",
        "stt_languages",
        "zolai_context",
        "zolai_system_prompt",
    } <= PUBLIC_TOOLS


def test_provider_error_codes_never_echo_messages_or_untrusted_code_attributes() -> None:
    class ProviderFailure(RuntimeError):
        code = "PROVIDER_INACTIVE"

    class UntrustedFailure(RuntimeError):
        code = "secret_file_path"

    secret = "/srv/private/provider.key"
    assert provider_error_code(ProviderFailure(secret), "PROVIDER_UNAVAILABLE") == "PROVIDER_INACTIVE"
    result = provider_error_code(UntrustedFailure(secret), "PROVIDER_UNAVAILABLE")
    assert result == "PROVIDER_UNAVAILABLE"
    assert secret not in result
