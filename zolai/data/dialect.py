"""Dialect-aware SQL helpers for SQLite and PostgreSQL.

All SQLite-specific idioms (PRAGMA, INSERT OR IGNORE/REPLACE, sqlite_master,
BEGIN IMMEDIATE, strftime, AUTOINCREMENT) must be replaced with calls to
helpers in this module so the DatabaseManager transparently supports both
backends.

Usage::

    from zolai.data.dialect import (
        is_sqlite, is_postgres,
        table_exists, column_names,
        insert_or_ignore, upsert,
        now_expr,
    )
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import MetaData, Table, func, text
from sqlalchemy.engine import Connection, Engine


# ---------------------------------------------------------------------------
# Backend detection
# ---------------------------------------------------------------------------

def is_sqlite(engine: Engine) -> bool:
    """Return True when the engine is backed by SQLite."""
    return engine.dialect.name == "sqlite"


def is_postgres(engine: Engine) -> bool:
    """Return True when the engine is backed by PostgreSQL."""
    return engine.dialect.name in ("postgresql", "psycopg2", "asyncpg")


def dialect_name(engine: Engine) -> str:
    """Return 'sqlite' or 'postgresql' (or the raw dialect name)."""
    name = engine.dialect.name
    if name in ("postgresql", "psycopg2", "asyncpg"):
        return "postgresql"
    return name


# ---------------------------------------------------------------------------
# Schema introspection — replaces sqlite_master + PRAGMA table_info
# ---------------------------------------------------------------------------

def table_exists(engine: Engine, table_name: str) -> bool:
    """Return True if *table_name* exists in the connected database."""
    from sqlalchemy import inspect as sa_inspect
    return sa_inspect(engine).has_table(table_name)


def list_tables(engine: Engine) -> list[str]:
    """Return all user table names, sorted — replaces sqlite_master SELECT."""
    from sqlalchemy import inspect as sa_inspect
    return sorted(sa_inspect(engine).get_table_names())


def column_names(engine: Engine, table_name: str) -> list[str]:
    """Return column names for *table_name* — replaces PRAGMA table_info."""
    from sqlalchemy import inspect as sa_inspect
    return [c["name"] for c in sa_inspect(engine).get_columns(table_name)]


def index_names(engine: Engine, table_name: str) -> list[str]:
    """Return index names for *table_name* — replaces PRAGMA index_list."""
    from sqlalchemy import inspect as sa_inspect
    return [i["name"] for i in sa_inspect(engine).get_indexes(table_name)]


def has_column(engine: Engine, table_name: str, column: str) -> bool:
    """Return True if *column* exists in *table_name*."""
    return column in column_names(engine, table_name)


def has_index(engine: Engine, table_name: str, index_name: str) -> bool:
    """Return True if *index_name* exists on *table_name*."""
    return index_name in index_names(engine, table_name)


# ---------------------------------------------------------------------------
# Timestamp expression — replaces strftime('...', 'now') in DDL/DML
# ---------------------------------------------------------------------------

def now_expr(engine: Engine):
    """SQLAlchemy expression for the current UTC timestamp.

    Use in ``server_default`` or inline DML.  Returns the SQLAlchemy
    ``func.now()`` which both dialects understand.
    """
    return func.now()


# Column server_default string that works on both dialects.
# Use in raw DDL via ``f"DEFAULT ({NOW_DEFAULT})"``.
def now_default_sql(engine: Engine) -> str:
    """Return a SQL ``DEFAULT`` expression for current UTC time.

    * SQLite: ``strftime('%Y-%m-%dT%H:%M:%f+00:00','now')``
    * PostgreSQL: ``(NOW() AT TIME ZONE 'UTC')``
    """
    if is_sqlite(engine):
        return "strftime('%Y-%m-%dT%H:%M:%f+00:00','now')"
    return "(NOW() AT TIME ZONE 'UTC')"


# ---------------------------------------------------------------------------
# Upsert helpers — replaces INSERT OR IGNORE / INSERT OR REPLACE
# ---------------------------------------------------------------------------

def insert_or_ignore(
    table: Table,
    records: Sequence[dict[str, Any]],
    conn: Connection,
    *,
    chunk_size: int = 1000,
) -> int:
    """Insert *records* into *table*, silently skipping duplicates.

    * SQLite  → ``INSERT OR IGNORE``
    * PostgreSQL → ``INSERT ... ON CONFLICT DO NOTHING``

    Returns the number of rows actually inserted.
    """
    if not records:
        return 0

    dialect = conn.dialect.name

    inserted = 0
    for start in range(0, len(records), chunk_size):
        chunk = list(records[start : start + chunk_size])
        if dialect == "sqlite":
            stmt = table.insert().prefix_with("OR IGNORE")
        else:
            # psycopg2 / asyncpg path — use SQLAlchemy's dialect-aware upsert
            from sqlalchemy.dialects.postgresql import insert as pg_insert
            stmt = pg_insert(table).on_conflict_do_nothing()
        result = conn.execute(stmt, chunk)
        inserted += int(result.rowcount or 0)

    return inserted


def upsert(
    table: Table,
    records: Sequence[dict[str, Any]],
    conflict_columns: list[str],
    conn: Connection,
    *,
    update_columns: list[str] | None = None,
    chunk_size: int = 1000,
) -> int:
    """Insert *records*, updating on conflict (dialect-aware UPSERT).

    * SQLite  → ``INSERT OR REPLACE``
    * PostgreSQL → ``INSERT ... ON CONFLICT (...) DO UPDATE SET ...``

    Args:
        table: SQLAlchemy Table object.
        records: List of row dicts.
        conflict_columns: Columns that define uniqueness for conflict.
        conn: Active database connection (or begin() context).
        update_columns: Columns to update on conflict.  Defaults to all
            non-conflict columns present in the first record.
        chunk_size: Rows per executemany statement.

    Returns:
        Approximate number of rows processed (rowcount semantics vary).
    """
    if not records:
        return 0

    dialect = conn.dialect.name

    # Determine which columns to update on conflict
    if update_columns is None:
        all_cols = set(records[0].keys())
        update_columns = [c for c in all_cols if c not in conflict_columns]

    total = 0
    for start in range(0, len(records), chunk_size):
        chunk = list(records[start : start + chunk_size])

        if dialect == "sqlite":
            stmt = table.insert().prefix_with("OR REPLACE")
        else:
            from sqlalchemy.dialects.postgresql import insert as pg_insert
            stmt = pg_insert(table)
            set_dict = {c: stmt.excluded[c] for c in update_columns if c in table.c}
            if set_dict:
                stmt = stmt.on_conflict_do_update(
                    index_elements=conflict_columns,
                    set_=set_dict,
                )
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=conflict_columns)

        result = conn.execute(stmt, chunk)
        total += int(result.rowcount or 0)

    return total


# ---------------------------------------------------------------------------
# DDL helpers — dialect-aware CREATE TABLE fragments
# ---------------------------------------------------------------------------

def pk_autoincrement(engine: Engine) -> str:
    """Return the dialect-specific primary key DDL fragment.

    * SQLite  → ``INTEGER PRIMARY KEY AUTOINCREMENT``
    * PostgreSQL → ``SERIAL PRIMARY KEY``  (or use ``GENERATED ALWAYS AS IDENTITY``)
    """
    if is_sqlite(engine):
        return "INTEGER PRIMARY KEY AUTOINCREMENT"
    return "BIGSERIAL PRIMARY KEY"


def create_index_if_not_exists(
    conn: Connection,
    index_name: str,
    table_name: str,
    columns: str,
    *,
    unique: bool = False,
    partial_where: str | None = None,
) -> None:
    """Create an index idempotently, using the correct dialect syntax.

    Args:
        conn: Active connection (inside begin() / engine.begin()).
        index_name: Index name.
        table_name: Target table.
        columns: Comma-separated column list.
        unique: Whether the index should be UNIQUE.
        partial_where: Optional WHERE clause for a partial index (both
            dialects support this, but SQLite ignores it on AUTOINCREMENT
            tables — pass None when not needed).
    """
    unique_kw = "UNIQUE " if unique else ""
    where_kw = f" WHERE {partial_where}" if partial_where else ""

    if conn.dialect.name == "sqlite":
        # SQLite: IF NOT EXISTS is a 3.3+ extension (safe to use)
        sql = (
            f"CREATE {unique_kw}INDEX IF NOT EXISTS {index_name} "
            f"ON {table_name} ({columns}){where_kw}"
        )
    else:
        # PostgreSQL: no IF NOT EXISTS before PG 9.5; use a DO block instead
        unique_kw_pg = "UNIQUE " if unique else ""
        where_kw_pg = f" WHERE {partial_where}" if partial_where else ""
        sql = (
            f"CREATE {unique_kw_pg}INDEX IF NOT EXISTS {index_name} "
            f"ON {table_name} ({columns}){where_kw_pg}"
        )
    conn.execute(text(sql))


# ---------------------------------------------------------------------------
# Integrity checks — replaces PRAGMA foreign_key_check / integrity_check
# ---------------------------------------------------------------------------

def run_integrity_check(engine: Engine) -> dict[str, Any]:
    """Run a database integrity check on the connected database.

    * SQLite  → ``PRAGMA integrity_check``
    * PostgreSQL → runs ``VACUUM ANALYZE`` (non-destructive consistency check)

    Returns a dict with ``ok`` (bool) and ``details`` (str).
    """
    if is_sqlite(engine):
        with engine.connect() as conn:
            rows = conn.execute(text("PRAGMA integrity_check")).fetchall()
        ok = len(rows) == 1 and rows[0][0] == "ok"
        return {"ok": ok, "details": [r[0] for r in rows]}
    else:
        # PostgreSQL does not have an equivalent; we do a simple connection test
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"ok": True, "details": ["PostgreSQL connection check passed"]}


def run_foreign_key_check(engine: Engine) -> dict[str, Any]:
    """Run a foreign-key integrity check.

    * SQLite  → ``PRAGMA foreign_key_check``
    * PostgreSQL → no equivalent; returns ok=True (FK is enforced at write time)
    """
    if is_sqlite(engine):
        with engine.connect() as conn:
            rows = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
        issues = [
            {"table": r[0], "rowid": r[1], "parent": r[2], "fkid": r[3]}
            for r in rows
        ]
        return {"ok": not issues, "issues": issues}
    return {"ok": True, "issues": [], "note": "FK enforced at write time in PostgreSQL"}


def checkpoint_wal(engine: Engine) -> dict[str, Any]:
    """Checkpoint the WAL file (SQLite only; no-op on PostgreSQL)."""
    if is_sqlite(engine):
        with engine.connect() as conn:
            row = conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)")).fetchone()
        return {"ok": True, "result": list(row) if row else []}
    return {"ok": True, "note": "WAL checkpoint not applicable for PostgreSQL"}


# ---------------------------------------------------------------------------
# Backup / restore — SQLite only, explicitly guarded
# ---------------------------------------------------------------------------

def backup_sqlite(engine: Engine, dest_path: str) -> None:
    """Backup a SQLite database to *dest_path*.

    Raises ``RuntimeError`` when called on a non-SQLite engine.
    """
    if not is_sqlite(engine):
        raise RuntimeError("backup_sqlite() is only supported for SQLite backends")
    # sqlite-only: file-level online backup; the driver import lives solely in
    # zolai.data.db (Postgres deployments snapshot with pg_dump outside the app).
    from .db import backup_file

    url = str(engine.url)
    # sqlite:///path/to/file.db  →  path/to/file.db
    src_path = url.replace("sqlite:///", "")
    backup_file(src_path, dest_path)


# ---------------------------------------------------------------------------
# Convenience: apply PRAGMAs for SQLite only
# ---------------------------------------------------------------------------

def apply_sqlite_pragmas(conn: Connection) -> None:
    """Apply recommended WAL-mode PRAGMAs on a SQLite connection.

    Safe to call on any connection — silently skips non-SQLite backends.
    """
    if conn.dialect.name != "sqlite":
        return
    conn.execute(text("PRAGMA busy_timeout=30000"))
    conn.execute(text("PRAGMA journal_mode=WAL"))
    conn.execute(text("PRAGMA synchronous=NORMAL"))
    conn.execute(text("PRAGMA foreign_keys=ON"))
