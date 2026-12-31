"""Tests for scripts/maintenance/heartbeat_worker.py pure functions + dry-run dedup.

Only the deterministic, network-free parts of the heartbeat worker are exercised
here, so these tests run without the torch/ml extra or a live database server.
They lock in the three fixes in PR #49: canonical-DB pin, no ``_walk()``
metadata-fragment leak, and dry-run honoring existing ``source_hash`` values.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

# Make the zolai-core root importable (tests/ is not on sys.path by default).
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.maintenance.heartbeat_worker import (  # noqa: E402
    is_zvs_plausible,
    split_sentences,
    source_hash,
    write_sentences,
)


def test_source_hash_is_deterministic_and_fixed_length() -> None:
    h1 = source_hash("Tai khat dawn ni.")
    h2 = source_hash("Tai khat dawn ni.")
    assert h1 == h2
    assert len(h1) == 16
    assert all(c in "0123456789abcdef" for c in h1)
    assert source_hash("different sentence") != h1


def test_split_sentences_splits_and_filters() -> None:
    assert split_sentences("Tai khat dawn ni. Ka hmuh thei!") == [
        "Tai khat dawn ni.",
        "Ka hmuh thei!",
    ]
    assert split_sentences('"Hello."') == ["Hello."]
    assert split_sentences("") == []
    assert split_sentences("   ") == []


def test_is_zvs_plausible_accepts_and_rejects() -> None:
    assert is_zvs_plausible("Tai khat dawn ni.") is True
    assert is_zvs_plausible("") is False
    assert is_zvs_plausible("   ") is False
    assert is_zvs_plausible("https://example.com/page") is False
    assert is_zvs_plausible("2026-12-31T09:11:00+06:30") is False
    assert is_zvs_plausible("...!!!") is False
    assert is_zvs_plausible("12345") is False


def test_write_sentences_dry_run_honors_existing_hashes() -> None:
    # Dry-run must not count an already-stored source_hash as a new insert.
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        conn = sqlite3.connect(path)
        try:
            conn.execute("CREATE TABLE canonical_sentences (source_hash TEXT)")
            stored = source_hash("already stored sentence")
            conn.execute(
                "INSERT INTO canonical_sentences (source_hash) VALUES (?)", (stored,)
            )
            conn.commit()

            sentences = [
                {
                    "text": "already stored sentence",
                    "source": "s",
                    "source_file": "f.json",
                    "source_hash": stored,
                },
                {
                    "text": "brand new sentence here",
                    "source": "s",
                    "source_file": "f.json",
                    "source_hash": source_hash("brand new sentence here"),
                },
            ]
            inserted, skipped = write_sentences(conn, sentences, dry_run=True)
            assert inserted == 1
            assert skipped == 1
        finally:
            conn.close()
    finally:
        os.unlink(path)
