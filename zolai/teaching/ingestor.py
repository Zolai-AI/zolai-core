"""Teaching ingestion layer — raw text → ``foundation_raw_corpus`` with SHA256 provenance.

Every row written to :data:`foundation_raw_corpus` carries a SHA256
``content_hash`` (deduplication key) and an ISO-8601 UTC
:func:`zolai.shared.clock.stamp()` ``imported_at`` timestamp.

DB access goes exclusively through :func:`zolai.data.db.connect` — never
direct ``sqlite3`` — so the same code runs against SQLite (default) or
PostgreSQL when ``ZOLAI_PG_URL`` / ``ZOLAI_POSTGRES_URL`` is configured.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from ..data.db import connect, table_exists
from ..shared.clock import stamp

logger = logging.getLogger(__name__)

#: Canonical raw layer table — mirrors ``zolai.data.models.FoundationRawCorpus``.
TABLE = "foundation_raw_corpus"


def _content_hash(text: str) -> str:
    """SHA256 hex digest of ``text`` — the provenance / dedup key."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ZolaiIngestor:
    """Ingest raw text / JSONL / file / wiki / dictionary / bible sources.

    Each source lands in ``foundation_raw_corpus`` keyed by its SHA256
    content hash, so re-ingesting the same content is a no-op (dedup).

    Args:
        db_path: Optional explicit store path.  ``None`` (default) opens the
            configured store via :func:`zolai.data.db.connect` (SQLite by
            default, PostgreSQL when a PG URL is set).  A scratch file or
            ``:memory:`` is always SQLite.
    """

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path

    def _conn(self):
        return connect(self.db_path)

    def check_readiness(self) -> dict[str, Any]:
        """Return whether ``foundation_raw_corpus`` exists in the configured store.

        Uses :func:`zolai.data.db.table_exists`, which works on both SQLite
        (``sqlite_master``) and PostgreSQL (``information_schema.tables``) so
        the same check runs regardless of the configured engine.

        Returns:
            Dict with ``ready`` (bool), ``table`` (the table name), and a
            human-readable ``message``.
        """
        try:
            with self._conn() as conn:
                ready = table_exists(conn, TABLE)
        except Exception as exc:  # pragma: no cover — env-dependent (misconfigured PG URL)
            return {
                "ready": False,
                "table": TABLE,
                "message": f"readiness check failed: {exc}",
            }
        if ready:
            return {
                "ready": True,
                "table": TABLE,
                "message": f"{TABLE} table exists — ingest is ready.",
            }
        return {
            "ready": False,
            "table": TABLE,
            "message": f"{TABLE} table is missing — create the raw layer before ingesting.",
        }

    def _dedupe_and_insert(
        self,
        conn,
        *,
        source_type: str,
        source_path: str,
        content: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Insert ``content`` unless its hash already exists (dedup).

        Returns a dict with ``skipped`` (bool) and ``content_hash``.
        """
        content_hash = _content_hash(content)
        exists = conn.execute(
            f"SELECT 1 FROM {TABLE} WHERE content_hash = :h LIMIT 1",
            {"h": content_hash},
        ).fetchone()
        if exists:
            return {"skipped": True, "content_hash": content_hash}

        conn.execute(
            f"""INSERT INTO {TABLE}
               (source_type, source_path, content_hash, payload, imported_at)
               VALUES (:src, :path, :hash, :payload, :ts)""",
            {
                "src": source_type,
                "path": source_path or "",
                "hash": content_hash,
                "payload": json.dumps(payload or {}, ensure_ascii=False),
                "ts": stamp(),
            },
        )
        return {"skipped": False, "content_hash": content_hash}

    # ── public API ──────────────────────────────────────────────────────

    def ingest_text(
        self,
        text: str,
        *,
        source_type: str = "text",
        source_path: str | None = None,
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """Ingest a single raw text string.

        Args:
            text: The raw text to store.
            source_type: Category tag (e.g. ``wiki``, ``dictionary``, ``bible``).
            source_path: Origin identifier for the text.
            batch_id: Optional batch tag, stored inside the payload.
        """
        payload: dict[str, Any] = {"text": text}
        if batch_id:
            payload["batch_id"] = batch_id
        with self._conn() as conn:
            result = self._dedupe_and_insert(
                conn,
                source_type=source_type,
                source_path=source_path or "",
                content=text,
                payload=payload,
            )
            conn.commit()
        if not result["skipped"]:
            logger.info("ingest_text: source_type=%s hash=%s", source_type, result["content_hash"][:12])
        return {
            "imported": 0 if result["skipped"] else 1,
            "skipped": 1 if result["skipped"] else 0,
            "errors": 0,
            "content_hash": result["content_hash"],
        }

    def ingest_jsonl(
        self,
        path: str | Path,
        *,
        source_type: str = "jsonl",
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """Ingest a JSONL file, one record per line.

        Invalid JSON lines are stored as ``{"raw": <line>}`` so nothing is
        silently dropped.

        Returns:
            Dict with ``imported``, ``skipped``, ``errors`` counts.
        """
        path = Path(path)
        if not path.exists():
            return {"imported": 0, "skipped": 0, "errors": 1, "error_msg": f"File not found: {path}"}

        imported = skipped = errors = 0
        with self._conn() as conn:
            with open(path, encoding="utf-8") as fh:
                for line_no, line in enumerate(fh, 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line)
                    except json.JSONDecodeError:
                        payload = {"raw": line}
                        errors += 1
                    content = json.dumps(payload, sort_keys=True, ensure_ascii=False)
                    payload["batch_id"] = batch_id or ""
                    result = self._dedupe_and_insert(
                        conn,
                        source_type=source_type,
                        source_path=str(path),
                        content=content,
                        payload=payload,
                    )
                    if result["skipped"]:
                        skipped += 1
                    else:
                        imported += 1
            conn.commit()
        logger.info("ingest_jsonl(%s): imported=%d skipped=%d errors=%d", path.name, imported, skipped, errors)
        return {"imported": imported, "skipped": skipped, "errors": errors}

    def ingest_file(
        self,
        path: str | Path,
        *,
        source_type: str = "file",
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """Ingest an entire file as one raw text record."""
        path = Path(path)
        if not path.exists():
            return {"imported": 0, "skipped": 0, "errors": 1, "error_msg": f"File not found: {path}"}

        text = path.read_text(encoding="utf-8")
        payload: dict[str, Any] = {"text": text, "size": len(text)}
        if batch_id:
            payload["batch_id"] = batch_id
        with self._conn() as conn:
            result = self._dedupe_and_insert(
                conn,
                source_type=source_type,
                source_path=str(path),
                content=text,
                payload=payload,
            )
            conn.commit()
        if result["skipped"]:
            return {"imported": 0, "skipped": 1, "errors": 0, "content_hash": result["content_hash"]}
        logger.info("ingest_file(%s): imported=1 hash=%s", path.name, result["content_hash"][:12])
        return {"imported": 1, "skipped": 0, "errors": 0, "content_hash": result["content_hash"]}

    def ingest_wiki_source(
        self,
        source_id: str,
        *,
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """Register a wiki source as a raw record tagged ``wiki``.

        The stored text is a provenance marker ``wiki:<source_id>``; callers
        that have the full wiki body should pass it through :meth:`ingest_text`
        with ``source_type="wiki"``.
        """
        return self.ingest_text(
            f"wiki:{source_id}",
            source_type="wiki",
            source_path=source_id,
            batch_id=batch_id,
        )

    def ingest_dictionary_source(
        self,
        source_id: str,
        *,
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """Register a dictionary source as a raw record tagged ``dictionary``."""
        return self.ingest_text(
            f"dictionary:{source_id}",
            source_type="dictionary",
            source_path=source_id,
            batch_id=batch_id,
        )

    def ingest_bible_source(
        self,
        source_id: str,
        *,
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """Register a bible source as a raw record tagged ``bible``."""
        return self.ingest_text(
            f"bible:{source_id}",
            source_type="bible",
            source_path=source_id,
            batch_id=batch_id,
        )
