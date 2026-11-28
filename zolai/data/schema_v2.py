"""Idempotent DDL for DB-first tables added by the migration.

These tables fill gaps that the first-generation import pipeline did NOT create
(e.g. ``knowledge_vectors``, ``ngram``, particle/verb databases) and that the
serving layer needs to read from SQLite instead of raw JSONL.

Every table carries the unified build metadata columns
(``import_batch_id``, ``source_file``, ``version``, ``imported_at``) so they
participate in the same versioning scheme as the pre-existing build tables
(see ``core/jsonl_pipeline_v3.py``).

Safe to call repeatedly: the schema is inspected first and a write transaction is
opened only when something is actually missing, so an up-to-date database is never
locked by a probe.
"""

from __future__ import annotations

import logging

from sqlalchemy import event, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

# Unified build-metadata columns appended to every new table.
_META_COLS = (
    "import_batch_id TEXT",
    "source_file TEXT",
    "version INTEGER DEFAULT 1",
    "imported_at TEXT",
)

#: The same columns as ALTER-ready DDL, keyed by column name. Quoted so a name
#: that collides with a keyword still adds cleanly.
_META_COL_DDL = {
    "import_batch_id": '"import_batch_id" TEXT',
    "source_file": '"source_file" TEXT',
    "version": '"version" INTEGER DEFAULT 1',
    "imported_at": '"imported_at" TEXT',
}

# DDL for the tables introduced by this migration. Order matters only for FK
# references (none here). Expressed as (table, [column DDL, ...]).
_EXTRA_TABLES: dict[str, list[str]] = {
    "knowledge_vectors": [
        "id TEXT PRIMARY KEY",
        "text TEXT NOT NULL",
        "metadata TEXT",  # JSON blob (dict)
        "embedding TEXT",  # JSON list of floats (or empty)
        "source_type TEXT",
        "source TEXT",
    ],
    "kg_nodes": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "node_type TEXT NOT NULL",
        "label TEXT NOT NULL",
        "properties TEXT NOT NULL DEFAULT '{}'",
        "source TEXT",
        "source_id TEXT",
        "confidence REAL DEFAULT 0.0",
        "created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))",
        "updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))",
    ],
    "kg_edges": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "source_id INTEGER NOT NULL",
        "target_id INTEGER NOT NULL",
        "relation TEXT NOT NULL",
        "properties TEXT NOT NULL DEFAULT '{}'",
        "confidence REAL DEFAULT 0.0",
        "source TEXT",
        "created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))",
        "updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))",
    ],
    "ngram": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "ngram_type TEXT NOT NULL",  # 'unigram' | 'bigram' | 'trigram'
        "word TEXT",  # unigram token
        "a TEXT",  # bigram/trigram first token
        "b TEXT",  # bigram/trigram second token
        "c TEXT",  # trigram third token
        "count INTEGER NOT NULL DEFAULT 0",
    ],
    "particle_database": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "particle TEXT NOT NULL",
        "function TEXT",
        "function_type TEXT",
        "meaning TEXT",
        "examples TEXT",  # JSON list
        "notes TEXT",
    ],
    "verb_database": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "verb TEXT NOT NULL",
        "stem TEXT",
        "verb_class TEXT",
        "tense TEXT",
        "meaning TEXT",
        "examples TEXT",  # JSON list
        "transitivity TEXT",
    ],
    "training_validation": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "exercise_id INTEGER",
        "level TEXT",
        "prompt TEXT",
        "expected TEXT",
        "predicted TEXT",
        "is_valid INTEGER DEFAULT 0",
        "error_codes TEXT",  # JSON list
        "checked_at TEXT",
    ],
    "simbu": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "text TEXT NOT NULL",
        "source TEXT",
        "type TEXT",
    ],
    "grammar_instructions": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "instruction TEXT NOT NULL",
        "input TEXT",
        "output TEXT",
    ],
    "corrections": [
        "id INTEGER PRIMARY KEY AUTOINCREMENT",
        "table_name TEXT NOT NULL",
        "row_id INTEGER",
        "field TEXT",
        "current_value TEXT",
        "proposed_value TEXT",
        "status TEXT DEFAULT 'pending'",
        "proposed_by TEXT",
        "proposed_at TEXT",
        "reviewed_by TEXT",
        "reviewed_at TEXT",
        "notes TEXT",
    ],
}


#: Additive non-meta columns on existing v2 tables (e.g. upgrading ``ngram``
#: from unigram+bigram to include trigram ``c``).
_EXTRA_UPGRADE_COL_DDL: dict[str, dict[str, str]] = {
    "ngram": {"c": '"c" TEXT'},
}


def _schema_plan(engine: Engine) -> tuple[list[str], list[tuple[str, str, str]]]:
    """``(tables to create, (table, col_name, col_ddl) triples to add)`` — reads only."""
    inspector = sa_inspect(engine)
    existing = set(inspector.get_table_names())
    missing_tables = [table for table in _EXTRA_TABLES if table not in existing]

    missing_cols: list[tuple[str, str, str]] = []
    for table in existing & set(_EXTRA_TABLES):
        cols = {c["name"] for c in inspector.get_columns(table)}
        for col, ddl in _META_COL_DDL.items():
            if col not in cols:
                missing_cols.append((table, col, ddl))
        for col, ddl in _EXTRA_UPGRADE_COL_DDL.get(table, {}).items():
            if col not in cols:
                missing_cols.append((table, col, ddl))
    return missing_tables, missing_cols


def ensure_schema_v2(engine: Engine) -> list[str]:
    """Create the migration tables (+ metadata columns), idempotently.

    The plan is computed before anything is written, so a database that already
    matches this schema is never opened for a write transaction. Used to be a
    ``BEGIN``/``COMMIT`` on every call, which made a read-only probe a writer
    against the live corpus.

    Returns the names of tables that were created (empty if none were new).
    """
    missing_tables, missing_cols = _schema_plan(engine)
    if not missing_tables and not missing_cols:
        return []

    with engine.begin() as conn:
        for table in missing_tables:
            ddl = ",\n    ".join([*_EXTRA_TABLES[table], *_META_COLS])
            conn.execute(text(f"CREATE TABLE {table} (\n    {ddl}\n)"))
            logger.info("  created table: %s", table)
        for table, col, ddl in missing_cols:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {ddl}"))
            logger.info("  added column: %s.%s", table, col)

    return missing_tables


def get_engine(db_path=None):
    """Common engine factory for the repository layer.

    Uses the canonical DB path from ``config.paths.zolai_db`` unless overridden,
    with the same busy_timeout/WAL/foreign-key settings used across the stack.

    Building an engine does not migrate anything — a caller that needs the v2
    tables calls :func:`ensure_schema_v2` (or :func:`migrate`) itself.
    """
    from sqlalchemy import create_engine

    from .database import sqlite_on_connect

    if db_path is None:
        from ..config import config

        db_path = config.paths.zolai_db

    engine = create_engine(
        f"sqlite:///{db_path}",
        echo=False,
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    event.listen(engine, "connect", sqlite_on_connect)
    return engine


def migrate(db_path=None):
    """Apply the v2 schema to the canonical database (or a given path)."""
    engine = get_engine(db_path)
    created = ensure_schema_v2(engine)
    print(f"[schema_v2] tables created: {created or 'none'}")
    return created
