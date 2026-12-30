"""IPA bridge improvements and per-word IPA storage tests.

Covers:
- aspirated consonant mappings (pʰ, tʰ, kʰ) added to IPA_ZOLAI_MAP
- IPA → Zolai and Zolai → IPA conversion with aspirated phonemes
- round-trip stability for aspirated IPA
- GET /ipa/words — cursor-paginated word + IPA pair listing
- GET /ipa/word/{word} — single-word IPA lookup
- PUT /ipa/word/{word} — set / correct IPA transcription
- POST /ipa/word/{word}/from-zolai — auto-generate IPA from orthography
- add_ipa_column_to_dictionary migration idempotency
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from zolai.api.server import create_app
from zolai.data.database import DatabaseManager, get_manager, reset_manager
from zolai.data.migrations import add_ipa_column_to_dictionary, run_all_migrations
from zolai.ipa.bridge import IPA_ZOLAI_MAP, ipa_to_zolai, round_trip_ipa_zolai, zolai_to_ipa

# ---------------------------------------------------------------------------
# Bridge tests
# ---------------------------------------------------------------------------

def test_aspirated_consonant_mappings():
    """Aspirated plosives map to their Zolai digraphs."""
    assert IPA_ZOLAI_MAP["pʰ"] == "ph"
    assert IPA_ZOLAI_MAP["tʰ"] == "th"
    assert IPA_ZOLAI_MAP["kʰ"] == "kh"


def test_zolai_to_ipa_with_aspirated():
    """Zolai aspirated digraphs convert back to IPA aspirated consonants."""
    assert zolai_to_ipa("ph") == "pʰ"
    assert zolai_to_ipa("th") == "tʰ"
    assert zolai_to_ipa("kh") == "kʰ"


def test_ipa_to_zolai_with_aspirated():
    """IPA aspirated consonants convert to Zolai aspirated digraphs."""
    assert ipa_to_zolai("pʰ") == "ph"
    assert ipa_to_zolai("tʰ") == "th"
    assert ipa_to_zolai("kʰ") == "kh"


def test_round_trip_stable_with_aspirated():
    """Round-trip IPA with aspirated consonants is stable (no syllable dots)."""
    # Dots are unmapped in the bridge and get bracket-flagged, which breaks
    # exact round-trip equality. Use IPA without dots for a stable round-trip.
    zolai, back, is_stable = round_trip_ipa_zolai("pʰatʰikʰu")
    assert is_stable is True
    # pʰ→ph, a→a, tʰ→th, i→i, kʰ→kh, u→u
    assert zolai == "phathikhu"


# ---------------------------------------------------------------------------
# Migration tests
# ---------------------------------------------------------------------------

def test_ipa_migration_idempotent(tmp_path):
    """Running the IPA column migration twice is a no-op the second time."""
    db_path = tmp_path / "ipa_test.db"
    mgr = DatabaseManager(f"sqlite:///{db_path}")
    mgr.init_db()

    # init_db() already creates the dictionary table with the ipa column
    # (from the ORM model), so the migration skips it.
    result1 = add_ipa_column_to_dictionary(mgr)
    assert "dictionary.ipa (already exists)" in result1["skipped"]
    assert result1["errors"] == []

    # Run again — still skipped
    result2 = add_ipa_column_to_dictionary(mgr)
    assert "dictionary.ipa (already exists)" in result2["skipped"]
    assert result2["errors"] == []

    mgr.dispose()


# ---------------------------------------------------------------------------
# API endpoint tests — each uses a throwaway SQLite DB
# ---------------------------------------------------------------------------

_TEST_WORDS = [
    ("ipa_test_pasian", "God", "pa˧˩.si˦.an˧˩", "dict"),
    ("ipa_test_gam", "earth", "kam˧˩", "dict"),
    ("ipa_test_topa", "Lord", "to˦.pa˧˩", "dict"),
]


def _make_client(tmp_path):
    """Create a TestClient backed by a throwaway DB with the IPA migration applied."""
    reset_manager()
    db_url = f"sqlite:///{tmp_path / 'ipa_api.db'}"
    mgr = get_manager(db_url)
    mgr.init_db()
    # Run migrations so all tables exist, then add IPA column
    run_all_migrations(mgr)
    add_ipa_column_to_dictionary(mgr)

    # Seed test words
    from sqlalchemy import MetaData, Table, insert
    md = MetaData()
    table = Table("dictionary", md, autoload_with=mgr.engine)
    with mgr.engine.connect() as conn:
        for zolai, english, ipa, source in _TEST_WORDS:
            conn.execute(insert(table), {
                "zolai": zolai,
                "english": english,
                "pos": "",
                "source": source,
                "ipa": ipa,
            })
        conn.commit()

    app = create_app()
    client = TestClient(app)
    return client, mgr


def test_ipa_words_list_endpoint(tmp_path):
    """GET /ipa/words returns word + IPA pairs."""
    client, mgr = _make_client(tmp_path)

    resp = client.get("/api/v1/ipa/words")
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    words = {item["word"] for item in data["items"]}
    for w, _, _, _ in _TEST_WORDS:
        assert w in words, f"{w} not in {words}"

    mgr.dispose()


def test_ipa_words_list_with_q_filter(tmp_path):
    """GET /ipa/words?q= filters by headword or IPA substring."""
    client, mgr = _make_client(tmp_path)

    resp = client.get("/api/v1/ipa/words?q=ipa_test_pasian")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 1
    assert data["items"][0]["word"] == "ipa_test_pasian"

    # Filter by IPA substring
    resp = client.get("/api/v1/ipa/words?q=kam")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 1
    assert data["items"][0]["word"] == "ipa_test_gam"

    mgr.dispose()


def test_ipa_words_cursor_pagination(tmp_path):
    """GET /ipa/words supports cursor pagination."""
    client, mgr = _make_client(tmp_path)

    # Page 1: limit 2
    resp = client.get("/api/v1/ipa/words?limit=2")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 2
    assert data["next_cursor"] is not None

    # Page 2: use cursor — should get the remaining item(s)
    cursor = data["next_cursor"]
    resp = client.get(f"/api/v1/ipa/words?limit=2&cursor={cursor}")
    assert resp.status_code == 200
    data2 = resp.json()
    assert len(data2["items"]) == 1
    # Page 2 items must differ from page 1
    page1_words = {item["word"] for item in data["items"]}
    page2_words = {item["word"] for item in data2["items"]}
    assert page1_words.isdisjoint(page2_words)

    mgr.dispose()


def test_ipa_word_get_endpoint(tmp_path):
    """GET /ipa/word/{word} returns the stored IPA."""
    client, mgr = _make_client(tmp_path)

    resp = client.get("/api/v1/ipa/word/ipa_test_pasian")
    assert resp.status_code == 200
    data = resp.json()
    assert data["word"] == "ipa_test_pasian"
    assert data["ipa"] == "pa˧˩.si˦.an˧˩"
    assert data["source"] == "dict"

    # Word not found → 404
    resp = client.get("/api/v1/ipa/word/nonexistent_word_xyz")
    assert resp.status_code == 404

    mgr.dispose()


def test_ipa_word_put_endpoint(tmp_path):
    """PUT /ipa/word/{word} sets IPA transcription."""
    client, mgr = _make_client(tmp_path)

    # Update existing word's IPA
    resp = client.put(
        "/api/v1/ipa/word/ipa_test_pasian",
        json={"ipa": "pa˦.si˧.an˥"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["word"] == "ipa_test_pasian"
    assert data["ipa"] == "pa˦.si˧.an˥"

    # Verify via GET
    resp = client.get("/api/v1/ipa/word/ipa_test_pasian")
    assert resp.status_code == 200
    assert resp.json()["ipa"] == "pa˦.si˧.an˥"

    mgr.dispose()


def test_ipa_word_put_creates_row_if_absent(tmp_path):
    """PUT /ipa/word/{word} creates a dictionary row if the word doesn't exist."""
    client, mgr = _make_client(tmp_path)

    resp = client.put(
        "/api/v1/ipa/word/ipa_test_keituh",
        json={"ipa": "kei˧˩.tu˦.h˧˩"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["word"] == "ipa_test_keituh"
    assert data["ipa"] == "kei˧˩.tu˦.h˧˩"

    # Verify via GET
    resp = client.get("/api/v1/ipa/word/ipa_test_keituh")
    assert resp.status_code == 200
    assert resp.json()["ipa"] == "kei˧˩.tu˦.h˧˩"

    mgr.dispose()


def test_ipa_from_zolai_endpoint(tmp_path):
    """POST /ipa/word/{word}/from-zolai generates IPA from orthography."""
    client, mgr = _make_client(tmp_path)

    resp = client.post(
        "/api/v1/ipa/word/ipa_test_pasian/from-zolai",
        json={"text": "ipa_test_pasian", "include_tones": False},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["word"] == "ipa_test_pasian"
    assert "ipa" in data
    assert len(data["ipa"]) > 0

    # Generation is a review-only preview. It must not overwrite the reviewed
    # transcription or insert a new dictionary row.
    from sqlalchemy import text

    with mgr.engine.connect() as conn:
        stored = conn.execute(
            text("SELECT ipa FROM dictionary WHERE zolai = 'ipa_test_pasian'")
        ).scalar_one()
        count = conn.execute(
            text("SELECT count(*) FROM dictionary WHERE zolai = 'ipa_test_pasian'")
        ).scalar_one()
    assert stored == "pa˧˩.si˦.an˧˩"
    assert count == 1

    mgr.dispose()
