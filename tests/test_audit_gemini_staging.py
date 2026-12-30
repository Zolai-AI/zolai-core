"""Focused safety tests for the Gemini staging evidence gate."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from scripts.maintenance import audit_gemini_staging as gate

DDL = """
CREATE TABLE foundation_staging_sentences (
 id INTEGER PRIMARY KEY, text TEXT NOT NULL, tokens TEXT NOT NULL DEFAULT '[]',
 pos_tags TEXT NOT NULL DEFAULT '[]', structure TEXT NOT NULL DEFAULT '{}',
 translation TEXT, grammar TEXT NOT NULL DEFAULT '{}', source_hash TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE TABLE dictionary (
 id INTEGER PRIMARY KEY, zolai TEXT NOT NULL, english TEXT, english_clean TEXT,
 myanmar TEXT, pos TEXT, source TEXT, is_deleted INTEGER DEFAULT 0,
 review_status TEXT DEFAULT 'unknown', pos_evidence TEXT DEFAULT 'unknown',
 source_type TEXT DEFAULT 'unknown', creator TEXT, zvs_compliance_status TEXT,
 confidence REAL, created_at TEXT, updated_at TEXT
);
CREATE TABLE data_audit_log (
 id INTEGER PRIMARY KEY, table_name TEXT NOT NULL, row_id INTEGER NOT NULL,
 field TEXT NOT NULL, old_value TEXT, new_value TEXT, changed_at TEXT NOT NULL,
 reason TEXT NOT NULL
);
CREATE TABLE bible_verses (id INTEGER PRIMARY KEY, zo_tdb77 TEXT, en_kJV TEXT);
CREATE TABLE articles (id INTEGER PRIMARY KEY, content TEXT);
CREATE TABLE translations (id INTEGER PRIMARY KEY, source TEXT, target TEXT, direction TEXT);
"""


def build_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(DDL)
        conn.executemany(
            "INSERT INTO foundation_staging_sentences "
            "(id,text,translation,pos_tags,source_hash,created_at) VALUES (?,?,?,?,?,?)",
            [
                (1, "Tuni in khaini em ka gawisa hi.", "Today I crush peanuts.", "NOUN", "gemini_browser", "now"),
                (
                    2,
                    "An huan sate singteh tawh ka tun hi.",
                    "I wrap rice with leaves.",
                    "VERB",
                    "gemini_browser",
                    "now",
                ),
            ],
        )
        conn.execute(
            "INSERT INTO dictionary (id,zolai,english,english_clean,pos,source) "
            "VALUES (1,'leibe','peanut','peanut','','wordlist')"
        )
        conn.execute("INSERT INTO bible_verses (zo_tdb77,en_kJV) VALUES ('Khaini a om hi.','It exists.')")
        conn.execute("INSERT INTO articles (content) VALUES ('khainiang khaini leibeel')")
        conn.commit()
    finally:
        conn.close()


def row_count(path: Path, table: str) -> int:
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    finally:
        conn.close()


def test_exact_token_matching_avoids_substring_false_positives() -> None:
    assert gate.has_exact_token("khaini", "khaini")
    assert not gate.has_exact_token("khainiang", "khaini")
    assert not gate.has_exact_token("leibeel", "leibe")


@pytest.mark.parametrize("term", ["myaepee", "leibe"])
def test_peter_peanut_terms_are_accepted_pending_review(term: str) -> None:
    result = gate.check_candidate(term, "peanut", "NOUN")
    assert result["accepted"] is True
    assert result["review_status"] == "pending_review"
    assert result["pos_status"] == "pending_review"


def test_khaini_peanut_is_rejected() -> None:
    result = gate.check_candidate("khaini", "peanut")
    assert result["accepted"] is False
    assert any("never" in violation for violation in result["violations"])


@pytest.mark.parametrize(
    ("zolai", "english", "accepted"),
    [
        ("Tuni ka pai hi.", "I go today.", True),
        ("Tunni ka pai hi.", "I go today.", False),
        ("Siavuan hong pai hi.", "The doctor comes.", True),
        ("zatui-siavuan hong pai hi.", "The doctor comes.", False),
        ("singteh tawh ka tun hi.", "I wrap it with leaves.", True),
        ("na tawh ka tun hi.", "I wrap it with leaves.", False),
        ("kongkhak", "door leaves", True),
    ],
)
def test_binding_terminology_rules(zolai: str, english: str, accepted: bool) -> None:
    assert gate.check_candidate(zolai, english)["accepted"] is accepted


def test_attestation_is_not_semantic_or_human_verification(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    build_db(path)
    conn = gate.connect_read_only(path)
    try:
        result = gate.audit_database(conn)
    finally:
        conn.close()
    record = next(row for row in result["records"] if row.get("id") == 1 and row["kind"] == "staging_sentence")
    assert "bible_attestation_only" in record["evidence_classes"]
    assert "crawled_attestation_only" in record["evidence_classes"]
    assert "parallel_semantic_support" not in record["evidence_classes"]
    assert record["human_verified"] is False


def test_missing_required_schema_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    sqlite3.connect(path).execute("CREATE TABLE dictionary (id INTEGER)").connection.close()
    conn = gate.connect_read_only(path)
    try:
        with pytest.raises(gate.AuditRefused):
            gate.inspect_schema(conn)
    finally:
        conn.close()


def test_conflicting_existing_peter_term_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    build_db(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO dictionary (zolai,english) VALUES ('myaepee','stone')")
    conn.commit()
    conn.close()
    ro = gate.connect_read_only(path)
    try:
        audit = gate.audit_database(ro)
        with pytest.raises(gate.AuditRefused, match="conflicting"):
            gate.build_manifest(ro, audit, path)
    finally:
        ro.close()


def test_audit_connection_is_read_only(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    build_db(path)
    before = path.read_bytes()
    conn = gate.connect_read_only(path)
    try:
        gate.audit_database(conn)
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM foundation_staging_sentences")
    finally:
        conn.close()
    assert path.read_bytes() == before


def test_apply_drift_rolls_back_every_operation(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    build_db(path)
    ro = gate.connect_read_only(path)
    try:
        audit = gate.audit_database(ro)
        manifest = gate.build_manifest(ro, audit, path)
    finally:
        ro.close()
    manifest["operations"].append({
        "action": "delete", "table": "foundation_staging_sentences", "key": {"id": 999},
        "expected_before": {
            "id": 999,
            "text": "missing",
            "translation": None,
            "pos_tags": "[]",
            "source_hash": "x",
            "created_at": "x",
        },
        "reason": "force drift",
    })
    with pytest.raises(gate.AuditRefused, match="drift"):
        gate.apply_manifest(path, manifest, dry_run=False)
    assert row_count(path, "foundation_staging_sentences") == 2
    assert row_count(path, "dictionary") == 1
    assert row_count(path, "data_audit_log") == 0


def test_dry_run_rolls_back_and_manifest_adds_pos_pending_term(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    build_db(path)
    ro = gate.connect_read_only(path)
    try:
        audit = gate.audit_database(ro)
        manifest = gate.build_manifest(ro, audit, path)
    finally:
        ro.close()
    insert = next(op for op in manifest["operations"] if op["action"] == "insert")
    assert insert["values"]["zolai"] == "myaepee"
    assert insert["values"]["review_status"] == "pending_review"
    assert insert["values"]["pos"] == ""
    summary = gate.apply_manifest(path, manifest, dry_run=True)
    assert summary["dry_run"] is True
    assert row_count(path, "foundation_staging_sentences") == 2
    assert row_count(path, "dictionary") == 1


def test_normalized_dedup_collapses_case_and_spacing() -> None:
    rows = [{"word": " Leibe "}, {"word": "leibe"}, {"word": "LEIBE"}, {"word": "myaepee"}]
    assert [row["word"] for row in gate.normalized_dedup(rows, "word")] == [" Leibe ", "myaepee"]


def test_manifest_json_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    build_db(path)
    ro = gate.connect_read_only(path)
    try:
        manifest = gate.build_manifest(ro, gate.audit_database(ro), path)
    finally:
        ro.close()
    assert json.loads(json.dumps(manifest))["manifest_version"] == 1
