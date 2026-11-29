"""Generic dual-engine database layer — the ONLY place zolai/ touches a driver.

Every module that needs a database connection calls :func:`connect` here instead
of importing ``sqlite3`` directly.  Storage is selected by **configuration**,
never by code:

    nothing set / ZOLAI_DB_PATH / sqlite:///…      → stdlib sqlite3 (default)
    ZOLAI_PG_URL | ZOLAI_POSTGRES_URL | postgres://… → psycopg (v3 or psycopg2)

Same convention (and same portability rules) as ``zolai-datasets/scripts/db.py``
and ``zolai-tts/src/zolai_tts/db/drivers.py``:

  * placeholders are written ``?`` (translated to ``%s`` on PostgreSQL);
    ``:name`` bind params are translated to ``%(name)s``;
  * booleans are stored as INTEGER 0/1;
  * timestamps are ISO-8601 UTC strings (:func:`now_iso`) — never
    ``strftime()`` / ``datetime('now')`` / ``CURRENT_TIMESTAMP`` in SQL;
  * JSON is stored as TEXT (no jsonb / SQLite JSON1);
  * upserts use ``INSERT … ON CONFLICT (…) DO UPDATE SET …``;
  * SQLite ``PRAGMA``s, ``sqlite_master`` inspection, and file-level backups
    live on the explicit sqlite path — use the guarded helpers here
    (:func:`table_columns`, :func:`table_names`, :func:`pragma`,
    :func:`backup_file`) rather than raw driver calls.

Path semantics of :func:`connect`:

  * ``connect()``                     → the *configured* store (Postgres when a
    PG URL is set, otherwise the canonical ``data/zolai.db``);
  * ``connect(<path to core zolai.db>)`` → identical to ``connect()`` — callers
    that pass the canonical path still honour the configured engine;
  * ``connect(<other file>)`` / ``:memory:`` → that SQLite file (scratch and
    offline stores are files by definition, on every deployment).
"""

from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

__all__ = [
    "connect",
    "resolve_url",
    "core_db_path",
    "is_postgres_configured",
    "row_to_dict",
    "now_iso",
    "changes",
    "table_columns",
    "table_info",
    "table_names_ordered",
    "sa_table_exists",
    "sa_table_columns",
    "json_field_check",
    "table_names",
    "table_exists",
    "pragma",
    "translate_ddl",
    "backup_file",
    "restore_file",
    "Row",
    "DBConnection",
    "DBRow",
    "DBCursor",
    "Error",
    "IntegrityError",
    "OperationalError",
    "ProgrammingError",
    "DbError",
]


class DbError(RuntimeError):
    """Raised when a database URL is unsupported or a driver is missing."""


# ── Engine / path resolution ────────────────────────────────────────────────


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def core_db_path() -> Path:
    """The canonical store path — resolved exactly like ``zolai.config``."""
    from ..config import config

    return Path(config.paths.db)


def is_postgres_configured() -> bool:
    """Whether the deployment selects PostgreSQL (config, not code)."""
    url = _env("ZOLAI_DB_URL")
    if url.lower().startswith(("postgres://", "postgresql://", "pg://")):
        return True
    return bool(_env("ZOLAI_POSTGRES_URL") or _env("ZOLAI_PG_URL"))


def _pg_url() -> str:
    url = (
        _env("ZOLAI_POSTGRES_URL")
        or _env("ZOLAI_PG_URL")
        or _env("ZOLAI_DB_URL")
    ).strip()
    for alias in ("postgres://", "pg://"):
        if url.lower().startswith(alias):
            return "postgresql://" + url[len(alias):]
    return url


def resolve_url(target: "str | Path | None" = None) -> tuple[str, str]:
    """Return ``(dialect, target)`` for a connect() argument. See module doc."""
    if target is None:
        if is_postgres_configured():
            return "postgres", _pg_url()
        return "sqlite", str(core_db_path())

    raw = str(target).strip()
    if not raw:
        return resolve_url(None)
    lowered = raw.lower()
    if lowered == ":memory:" or lowered.startswith("file::memory:"):
        return "sqlite", raw
    if "://" in raw:
        if lowered.startswith(("postgres://", "postgresql://", "pg://")):
            return "postgres", _pg_url_alias(raw)
        if lowered.startswith("sqlite://"):
            # sqlite:///abs/x.db → "/abs/x.db"; sqlite://rel/x.db → "rel/x.db".
            path = raw[len("sqlite://"):]
            return "sqlite", path or ":memory:"
        scheme = raw.split("://", 1)[0]
        raise DbError(
            f"Unsupported database URL scheme {scheme!r}. "
            "Use sqlite:///path or postgresql://user:pass@host:5432/db"
        )

    # A filesystem path. If it names the canonical store, the configured engine
    # wins (so ``connect(str(config.paths.db))`` switches to Postgres together
    # with the rest of the app); any other file is a local SQLite store.
    path = Path(raw).expanduser()
    try:
        same_as_core = path.resolve() == core_db_path().resolve()
    except OSError:
        same_as_core = False
    if same_as_core and is_postgres_configured():
        return "postgres", _pg_url()
    return "sqlite", str(path)


def _pg_url_alias(url: str) -> str:
    for alias in ("postgres://", "pg://"):
        if url.lower().startswith(alias):
            return "postgresql://" + url[len(alias):]
    return url


# ── Rows ─────────────────────────────────────────────────────────────────────


class Row:
    """Dict-like row mirroring ``sqlite3.Row`` semantics on PostgreSQL."""

    __slots__ = ("_keys", "_values", "_map")

    def __init__(self, keys: tuple[str, ...], values: tuple[Any, ...]) -> None:
        self._keys = keys
        self._values = values
        self._map = dict(zip(keys, values))

    def keys(self) -> tuple[str, ...]:
        return self._keys

    def values(self) -> tuple[Any, ...]:
        return self._values

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return self._map[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._map.get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self._map

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"Row({self._map!r})"


def row_to_dict(row: Any) -> Any:
    """Normalize a row from either engine into a plain dict (``None`` passes)."""
    if row is None:
        return None
    if isinstance(row, dict):
        return row
    if isinstance(row, Row):
        return dict(zip(row.keys(), row.values()))
    if hasattr(row, "keys"):  # sqlite3.Row / psycopg2 RealDictRow
        return {k: row[k] for k in row.keys()}
    return row


# ── Exceptions (engine-aware, safe to ``except`` on either engine) ──────────


def _error_union(basename: str) -> Any:
    """A tuple (or class) of ``basename`` error types for every driver present.

    Works in ``except db.Error as exc:`` on both engines.  When only sqlite is
    configured (the common case) the sqlite3 class itself is returned so
    ``raise``-site use also keeps working.
    """
    classes: list[type] = [getattr(sqlite3, basename)]
    for modname in ("psycopg", "psycopg2"):
        try:
            module = __import__(modname, fromlist=["errors"])
            errors = getattr(module, "errors", module)
            cls = getattr(errors, basename, None) or getattr(module, basename, None)
            if cls is not None:
                classes.append(cls)
        except ImportError:
            continue
    if len(classes) == 1:
        return classes[0]
    return tuple(classes)


Error = _error_union("Error")
IntegrityError = _error_union("IntegrityError")
OperationalError = _error_union("OperationalError")
ProgrammingError = _error_union("ProgrammingError")


# ── Portable helpers ─────────────────────────────────────────────────────────


def now_iso() -> str:
    """UTC ISO-8601 timestamp string — the portable DEFAULT/current time."""
    return datetime.now(timezone.utc).isoformat()


def changes(conn: Any) -> int:
    """Affected-row count of the last statement on either engine."""
    if getattr(conn, "dialect", "sqlite") == "postgres":
        cur = getattr(conn, "_last_cursor", None)
        return int(getattr(cur, "rowcount", 0) or 0)
    return int(conn.execute("SELECT changes()").fetchone()[0] or 0)


def table_columns(conn: Any, table: str) -> list[str]:
    """Live column names of ``table`` (empty list when absent), both engines."""
    if getattr(conn, "dialect", "sqlite") == "postgres":
        cur = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
            (table.lower(),),
        )
        return [str(r[0]) for r in cur.fetchall()]
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


def table_info(conn: Any, table: str) -> list[dict[str, Any]]:
    """Detailed column schema — the ``PRAGMA table_info`` shape on both engines.

    Each dict: ``cid, name, type, notnull, dflt_value, pk``. On PostgreSQL the
    ``cid``/``pk`` fields come from ``ordinal_position`` and the primary-key
    constraint; ``type`` is the SQL type name (not SQLite affinity).
    """
    if getattr(conn, "dialect", "sqlite") == "postgres":
        rows = conn.execute(
            "SELECT ordinal_position, column_name, data_type, "
            "CASE WHEN is_nullable = 'NO' THEN 1 ELSE 0 END, column_default "
            "FROM information_schema.columns WHERE table_name = ? "
            "ORDER BY ordinal_position",
            (table.lower(),),
        ).fetchall()
        pk = {
            str(r[0])
            for r in conn.execute(
                "SELECT k.column_name FROM information_schema.table_constraints c "
                "JOIN information_schema.key_column_usage k "
                "ON k.constraint_name = c.constraint_name "
                "AND k.table_name = c.table_name "
                "WHERE c.constraint_type = 'PRIMARY KEY' AND k.table_name = ?",
                (table.lower(),),
            ).fetchall()
        }
        return [
            {
                "cid": int(r[0]),
                "name": str(r[1]),
                "type": str(r[2]),
                "notnull": int(r[3]),
                "dflt_value": r[4],
                "pk": 1 if str(r[1]) in pk else 0,
            }
            for r in rows
        ]
    return [
        {
            "cid": int(row[0]),
            "name": str(row[1]),
            "type": str(row[2]),
            "notnull": int(row[3]),
            "dflt_value": row[4],
            "pk": int(row[5]),
        }
        for row in conn.execute(f'PRAGMA table_info("{table}")')
    ]


def table_names(conn: Any) -> set[str]:
    """All user table names, both engines."""
    return set(table_names_ordered(conn))


def table_names_ordered(conn: Any) -> list[str]:
    """User table/view names in name order (SQL-side ORDER BY, both engines)."""
    if getattr(conn, "dialect", "sqlite") == "postgres":
        cur = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name"
        )
    else:
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    return [str(r[0]) for r in cur.fetchall()]


def table_exists(conn: Any, table: str) -> bool:
    return table in {t.lower() for t in table_names(conn)}


def pragma(conn: Any, statement: str) -> Any:
    """Run a SQLite ``PRAGMA`` — explicit sqlite-only escape hatch.

    Raises :class:`DbError` on the PostgreSQL path so a sqlite-only maintenance
    step fails loudly instead of silently skipping tuning.
    """
    if getattr(conn, "dialect", "sqlite") != "sqlite":
        raise DbError(f"PRAGMA is sqlite-only; refusing {statement!r} on postgres")
    return conn.execute(f"PRAGMA {statement}").fetchall()


# ── SQLAlchemy-side helpers (for code holding a SQLAlchemy Connection) ─────


def sa_table_exists(sa_conn: Any, table: str) -> bool:
    """``has_table`` on a SQLAlchemy Connection/Engine — both dialects."""
    from sqlalchemy import inspect as sa_inspect

    return sa_inspect(sa_conn).has_table(table)


def sa_table_columns(sa_conn: Any, table: str) -> set[str]:
    """Live column names via SQLAlchemy reflection (replaces PRAGMA table_info)."""
    from sqlalchemy import inspect as sa_inspect

    if not sa_inspect(sa_conn).has_table(table):
        return set()
    return {str(c["name"]) for c in sa_inspect(sa_conn).get_columns(table)}


def json_field_check(engine: Any, column: str, key: str) -> str:
    """Portable SQL expression extracting ``key`` from a JSON-in-TEXT column.

    SQLite has JSON1; PostgreSQL needs ``::json ->>``. Returns an expression
    comparable with a bind param (``<expr> IS NOT :m`` / ``= :v``).
    """
    if getattr(engine.dialect, "name", "") == "sqlite":
        return f"json_extract({column}, '$.{key}')"
    return f"({column}::json ->> '{key}')"


_INSERT_RE = re.compile(r"^\s*insert\b", re.IGNORECASE)
_RETURNING_RE = re.compile(r"\breturning\b", re.IGNORECASE)
_INSERT_TARGET_RE = re.compile(
    r"^\s*insert\s+(?:or\s+\w+\s+)?into\s+([A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)?)",
    re.IGNORECASE,
)
_NAMED_PARAM_RE = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)")


def translate_ddl(sql: str) -> list[str]:
    """Split a sqlite-flavoured DDL script into PostgreSQL-valid statements."""
    statements: list[str] = []
    for chunk in sql.split(";"):
        lines = chunk.strip().splitlines()
        while lines and (not lines[0].strip() or lines[0].lstrip().startswith("--")):
            lines.pop(0)
        body = "\n".join(lines).strip()
        if not body or body.upper().startswith("PRAGMA"):
            continue
        statements.append(body.replace("AUTOINCREMENT", "GENERATED BY DEFAULT AS IDENTITY"))
    return statements


def _translate(sql: str) -> str:
    """``?`` → ``%s`` and ``:name`` → ``%(name)s`` for the psycopg path."""
    out = sql.replace("?", "%s")
    # Named binds must not collide with the '%s' we just emitted or with '::' casts.
    return _NAMED_PARAM_RE.sub(r"%(\1)s", out)


# ── SQLite path ──────────────────────────────────────────────────────────────


class SqliteConn(sqlite3.Connection):
    """sqlite3.Connection plus the dual-engine surface (``dialect``, helpers).

    Returning the native connection keeps every existing call site working
    unchanged: cursors, ``with conn:`` transactions, executemany, ``:name``
    binds.  Row factory and pragmas are applied by :func:`_open_sqlite`.
    """

    dialect = "sqlite"

    def translate(self, sql: str) -> str:
        return sql

    def fetchone(self, sql: str, params: Iterable[Any] = ()) -> Any:
        return self.execute(sql, tuple(params) if not isinstance(params, dict) else params).fetchone()

    def fetchall(self, sql: str, params: Iterable[Any] = ()) -> list[Any]:
        return self.execute(sql, tuple(params) if not isinstance(params, dict) else params).fetchall()


def _open_sqlite(path: str, timeout: float, **kwargs: Any) -> SqliteConn:
    # callers may pass uri=True explicitly; merge instead of colliding in the
    # sqlite3.connect(**{...}, **kwargs) expansion below.
    explicit_uri = kwargs.pop("uri", None)
    uri = bool(path.startswith("file:")) if explicit_uri is None else bool(explicit_uri)
    if not uri and path != ":memory:" and "?" not in path:
        p = Path(path).expanduser()
        if p.parent and str(p.parent) != "":
            p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        path, timeout=timeout, check_same_thread=False,
        factory=SqliteConn, **({"uri": True} if uri else {}), **kwargs,
    )
    conn.row_factory = sqlite3.Row
    # sqlite-only: WAL/busy_timeout/foreign_keys tuning never reaches Postgres.
    # WAL flips the whole file's journal mode, so a read-only URI connection
    # (``?mode=ro``) cannot set it — skip it there; the other PRAGMAs are
    # per-connection settings and stay applied.
    if not (uri and ("mode=ro" in path or "immutable=1" in path)):
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
    return conn


# ── PostgreSQL path (psycopg facade over the same DB-API surface) ────────────


class _PgCursor:
    def __init__(self, raw: Any, conn: "PgConn") -> None:
        self._raw = raw
        self._conn = conn
        self._lastrowid: Any = None

    def execute(self, sql: str, params: Iterable[Any] = ()) -> "_PgCursor":
        translated = self._conn.translate(sql)
        self._lastrowid = None
        bound = dict(params) if isinstance(params, dict) else tuple(params) if params else None
        if _INSERT_RE.match(translated) and not _RETURNING_RE.search(translated) and not isinstance(bound, dict):
            match = _INSERT_TARGET_RE.match(translated)
            if match and self._conn._table_has_id(match.group(1)):
                body = translated.rstrip().rstrip(";")
                self._raw.execute(body + " RETURNING id", bound)
                row = self._raw.fetchone()
                self._lastrowid = row[0] if row else None
                return self
        self._raw.execute(translated, bound)
        return self

    def executemany(self, sql: str, seq: Iterable[Iterable[Any]]) -> "_PgCursor":
        self._raw.executemany(self._conn.translate(sql), [tuple(p) for p in seq])
        return self

    def _wrap(self, row: Any) -> Any:
        if row is None or isinstance(row, (dict, Row)):
            return row
        keys = tuple(d[0] for d in (self._raw.description or ()))
        return Row(keys, tuple(row))

    def fetchone(self) -> Any:
        return self._wrap(self._raw.fetchone())

    def fetchall(self) -> list[Any]:
        return [self._wrap(r) for r in self._raw.fetchall()]

    def fetchmany(self, size: int | None = None) -> list[Any]:
        rows = self._raw.fetchmany(size) if size else self._raw.fetchmany()
        return [self._wrap(r) for r in rows]

    @property
    def rowcount(self) -> int:
        return self._raw.rowcount

    @property
    def lastrowid(self) -> Any:
        return self._lastrowid if self._lastrowid is not None else getattr(self._raw, "lastrowid", None)

    def close(self) -> None:
        self._raw.close()

    def __enter__(self) -> "_PgCursor":
        return self

    def __exit__(self, *exc: Any) -> bool:
        self.close()
        return False

    def __iter__(self):
        return iter(self.fetchall())


class PgConn:
    """PostgreSQL connection exposing the same surface as :class:`SqliteConn`."""

    dialect = "postgres"

    @property
    def row_factory(self) -> Any:
        return Row

    @row_factory.setter
    def row_factory(self, value: Any) -> None:
        pass  # call sites assign sqlite3.Row; PgConn rows are already dict-like

    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo
        self._raw: Any = None
        self._id_columns: dict[str, bool] = {}
        self._last_cursor: Any = None

    def _import(self):
        try:
            import psycopg

            return psycopg
        except ImportError:
            pass
        try:
            import psycopg2 as legacy

            return legacy
        except ImportError as exc:
            raise DbError(
                'PostgreSQL needs a psycopg driver: pip install "psycopg[binary]" '
                "(psycopg2-binary, already a core dependency, also works)"
            ) from exc

    @property
    def raw(self) -> Any:
        if self._raw is None:
            self._raw = self._import().connect(self.conninfo)
        return self._raw

    def translate(self, sql: str) -> str:
        return _translate(sql).replace(
            "AUTOINCREMENT", "GENERATED BY DEFAULT AS IDENTITY"
        )

    def _table_has_id(self, table: str) -> bool:
        key = table.lower()
        if key not in self._id_columns:
            name = key.rsplit(".", 1)[-1].strip('"')
            cursor = self.raw.cursor()
            try:
                cursor.execute(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_name = %s AND column_name = 'id' LIMIT 1",
                    (name,),
                )
                self._id_columns[key] = cursor.fetchone() is not None
            finally:
                cursor.close()
        return self._id_columns[key]

    def cursor(self) -> _PgCursor:
        return _PgCursor(self.raw.cursor(), self)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> _PgCursor:
        cur = self.cursor().execute(sql, params)
        self._last_cursor = cur
        return cur

    def executemany(self, sql: str, seq: Iterable[Iterable[Any]]) -> None:
        cur = self.cursor()
        cur.executemany(sql, seq)
        cur.close()

    def fetchone(self, sql: str, params: Iterable[Any] = ()) -> Any:
        return self.execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: Iterable[Any] = ()) -> list[Any]:
        return self.execute(sql, params).fetchall()

    def executescript(self, sql: str) -> None:
        for statement in translate_ddl(sql):
            self.execute(statement)

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        if self._raw is not None:
            self._raw.rollback()

    def close(self) -> None:
        if self._raw is not None:
            self._raw.close()
            self._raw = None

    def __enter__(self) -> "PgConn":
        self.raw
        return self

    def __exit__(self, *exc: Any) -> bool:
        if exc[0] is None:
            self.commit()
        else:
            self.rollback()
        return False


DBConnection = Any  # SqliteConn | PgConn — structurally DB-API on both engines
DBRow = Any         # sqlite3.Row on the SQLite path, Row on the PostgreSQL path
DBCursor = Any      # sqlite3.Cursor on the SQLite path, _PgCursor on PostgreSQL


# ── Public entry point ───────────────────────────────────────────────────────


def connect(
    db_path: "str | Path | None" = None,
    *,
    timeout: float = 30.0,
    **driver_kwargs: Any,
) -> Any:
    """Open a dual-engine connection.  Drop-in for ``sqlite3.connect``.

    See the module docstring for the engine/path semantics.  Extra
    ``driver_kwargs`` (e.g. ``isolation_level=None`` for autocommit) pass to
    ``sqlite3.connect`` on the SQLite path and are ignored on PostgreSQL.
    """
    dialect, target = resolve_url(db_path)
    if dialect == "sqlite":
        return _open_sqlite(target, timeout, **driver_kwargs)
    if driver_kwargs:
        # autocommit parity: callers using isolation_level=None drive explicit
        # BEGIN/COMMIT; psycopg runs implicit-transaction either way, and the
        # portable statement set (upsert/ON CONFLICT) does not depend on it.
        pass
    return PgConn(target)


# ── File-level backup/restore (sqlite-only, kept in one place) ──────────────


def backup_file(src: "str | Path", dst: "str | Path") -> None:
    """Online-backup one SQLite file into another (``dst`` may exist)."""
    # sqlite-only: file-level online backup has no server equivalent; Postgres
    # deployments snapshot with pg_dump outside the app.
    source = sqlite3.connect(str(src))
    try:
        target = sqlite3.connect(str(dst))
        try:
            with target:
                source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def restore_file(src_backup: "str | Path", dst: "str | Path") -> None:
    """Restore a SQLite file from a backup taken by :func:`backup_file`."""
    # sqlite-only: see backup_file.
    source = sqlite3.connect(str(src_backup))
    try:
        target = sqlite3.connect(str(dst))
        try:
            with target:
                source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
