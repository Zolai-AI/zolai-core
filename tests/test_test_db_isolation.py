"""Regression tests for the suite's canonical-database connection fence."""

from __future__ import annotations

from pathlib import Path

import conftest
import pytest


def test_canonical_writable_connection_fails_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    canonical = tmp_path / "canonical.db"
    canonical.write_bytes(b"not opened")
    before = canonical.stat()
    monkeypatch.setattr(conftest, "PROTECTED_DBS", frozenset({canonical.resolve()}))

    with pytest.raises(RuntimeError, match="refused a writable connection"):
        conftest._fenced_connect(canonical)

    after = canonical.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)


def test_canonical_read_only_uri_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    canonical = tmp_path / "canonical.db"
    with conftest._CONNECT(canonical) as conn:
        conn.execute("CREATE TABLE sample (value TEXT)")
        conn.execute("INSERT INTO sample VALUES ('safe')")
    monkeypatch.setattr(conftest, "PROTECTED_DBS", frozenset({canonical.resolve()}))

    uri = f"file:{canonical}?mode=ro&immutable=1"
    with conftest._fenced_connect(uri, uri=True) as conn:
        assert conn.execute("SELECT value FROM sample").fetchone()[0] == "safe"


def test_audit_fence_blocks_captured_sqlite_connect_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    canonical = tmp_path / "canonical.db"
    monkeypatch.setattr(conftest, "PROTECTED_DBS", frozenset({canonical.resolve()}))

    with pytest.raises(RuntimeError, match="audit hook refused SQLite open"):
        conftest._CONNECT(canonical)
