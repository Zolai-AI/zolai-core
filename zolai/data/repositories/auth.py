"""Auth-lane repositories — SQL for ``api_keys`` and the audit trail writes.

Everything ``zolai/api/auth.py`` and ``zolai/api/session_auth.py`` used to
execute inline now lives here as named operations. The service modules keep
their behaviour — caching, throttles, HMAC compare, expiry/revocation checks,
role guards, audit logging policy — while the *SQL text* belongs to the data
layer. Methods accept an optional open transaction ``conn`` so multi-statement
operations (rotation, guarded role changes) stay atomic in the caller's
``engine.begin()`` block.

All statements use ``:name`` binds and portable SQL — safe on SQLite and
PostgreSQL through the SQLAlchemy engine the ``DatabaseManager`` configures.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

_KEY_COLUMNS = (
    "id, name, key_prefix, key_hash, scopes, created_by, created_at, "
    "expires_at, last_used_at, revoked_at"
)


class AuditTrailRepository:
    """Append-only writes to ``data_audit_log`` (never a secret)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def append(
        self,
        *,
        table_name: str,
        row_id: int,
        field: str,
        old_value: str | None,
        new_value: str | None,
        changed_at: str,
        reason: str,
        conn: Any = None,
    ) -> None:
        stmt = text(
            "INSERT INTO data_audit_log "
            "(table_name, row_id, field, old_value, new_value, changed_at, reason) "
            "VALUES (:table_name, :row_id, :field, :old_value, :new_value, :changed_at, :reason)"
        )
        params = {
            "table_name": table_name,
            "row_id": int(row_id),
            "field": field,
            "old_value": old_value,
            "new_value": new_value,
            "changed_at": changed_at,
            "reason": reason,
        }
        if conn is not None:
            conn.execute(stmt, params)
            return
        with self._engine.begin() as txn:
            txn.execute(stmt, params)


class ApiKeysRepository:
    """Named SQL over the ``api_keys`` table."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # -- reads ---------------------------------------------------------------

    def lookup_by_hash(self, key_hash: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT {_KEY_COLUMNS} FROM api_keys WHERE key_hash = :h"),
                {"h": key_hash},
            ).first()
        return dict(row._mapping) if row is not None else None

    def list_keys(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(f"SELECT {_KEY_COLUMNS} FROM api_keys ORDER BY id")
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def get_key(self, key_id: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT {_KEY_COLUMNS} FROM api_keys WHERE id = :id"),
                {"id": int(key_id)},
            ).first()
        return dict(row._mapping) if row is not None else None

    def find_by_prefix(self, prefix: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    f"SELECT {_KEY_COLUMNS} FROM api_keys "
                    "WHERE key_prefix = :p OR (key_prefix LIKE :like AND revoked_at IS NULL) "
                    "ORDER BY id LIMIT 1"
                ),
                {"p": prefix, "like": f"{prefix}%"},
            ).first()
        return dict(row._mapping) if row is not None else None

    def select_row_by_hash(self, key_hash: str, conn: Any) -> dict[str, Any] | None:
        """Full-row fetch inside the caller's transaction (post-INSERT read)."""
        row = conn.execute(
            text("SELECT * FROM api_keys WHERE key_hash = :h"), {"h": key_hash}
        ).first()
        return dict(row._mapping) if row is not None else None

    # -- writes ---------------------------------------------------------------

    def touch_last_used(self, key_id: int, last_used: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text("UPDATE api_keys SET last_used_at = :stamp WHERE id = :id"),
                {"stamp": last_used, "id": int(key_id)},
            )

    def insert_key(self, conn: Any, params: dict[str, Any]) -> None:
        conn.execute(
            text(
                "INSERT INTO api_keys "
                "(name, key_prefix, key_hash, scopes, created_by, expires_at) "
                "VALUES (:name, :key_prefix, :key_hash, :scopes, :created_by, :expires_at)"
            ),
            params,
        )

    def key_params(
        self,
        *,
        name: str,
        key_prefix: str,
        key_hash: str,
        scopes_json: str,
        created_by: str,
        expires_at: str | None,
    ) -> dict[str, Any]:
        """Bind-parameter shape shared by create + rotate inserts."""
        return {
            "name": name,
            "key_prefix": key_prefix,
            "key_hash": key_hash,
            "scopes": scopes_json,
            "created_by": created_by,
            "expires_at": expires_at,
        }

    def revoke(self, conn: Any, key_id: int, revoked_at: str) -> None:
        conn.execute(
            text("UPDATE api_keys SET revoked_at = :revoked_at WHERE id = :id"),
            {"revoked_at": revoked_at, "id": int(key_id)},
        )
