"""User/session/role-request repository — SQL lane for ``zolai/api/session_auth.py``.

The service module keeps its behaviour (username normalisation, argon2,
throttles, role guards, cache invalidation, audit policy); every SQL statement
lives here. Write primitives accept the caller's open transaction ``conn`` so
multi-statement operations (disable + revoke sessions, rotate, guarded role
changes) stay atomic exactly as before.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

_USER_COLUMNS = (
    "id, username, password_hash, display_name, role, enabled, created_at, "
    "updated_at, last_login"
)
_ROLE_REQUEST_COLUMNS = (
    "id, user_id, username, requested_role, reason, status, created_at, "
    "decided_by, decided_at, note"
)
_SESSION_LIST_COLUMNS = (
    "id, created_at, expires_at, revoked_at, last_used_at, created_by_ip"
)


class UserAccountRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # -- users: reads ---------------------------------------------------------

    def get_user(self, username: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT {_USER_COLUMNS} FROM users WHERE username = :username"),
                {"username": username},
            ).first()
        return dict(row._mapping) if row is not None else None

    def list_users(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(f"SELECT {_USER_COLUMNS} FROM users ORDER BY id")
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def enabled_superadmin_count(self, conn: Any) -> int:
        """Counted on the caller's transaction (guard + write must not split)."""
        return int(
            conn.execute(
                text("SELECT COUNT(*) FROM users WHERE role = :role AND enabled = 1"),
                {"role": "superadmin"},
            ).scalar_one()
        )

    # -- users: writes (caller-owned transaction) ------------------------------

    def insert_user(self, conn: Any, params: dict[str, Any]) -> None:
        conn.execute(
            text(
                "INSERT INTO users (username, password_hash, display_name, role) "
                "VALUES (:username, :password_hash, :display_name, :role)"
            ),
            params,
        )

    def select_user_by_name(self, conn: Any, username: str) -> dict[str, Any] | None:
        row = conn.execute(
            text(f"SELECT {_USER_COLUMNS} FROM users WHERE username = :username"),
            {"username": username},
        ).first()
        return dict(row._mapping) if row is not None else None

    def set_enabled(self, conn: Any, user_id: int, flag: int, stamp: str) -> None:
        conn.execute(
            text("UPDATE users SET enabled = :enabled, updated_at = :stamp WHERE id = :id"),
            {"enabled": flag, "stamp": stamp, "id": int(user_id)},
        )

    def set_role(self, conn: Any, user_id: int, role: str, stamp: str) -> None:
        conn.execute(
            text("UPDATE users SET role = :role, updated_at = :stamp WHERE id = :id"),
            {"role": role, "stamp": stamp, "id": int(user_id)},
        )

    def set_password(self, conn: Any, user_id: int, digest: str, stamp: str) -> None:
        conn.execute(
            text(
                "UPDATE users SET password_hash = :digest, updated_at = :stamp WHERE id = :id"
            ),
            {"digest": digest, "stamp": stamp, "id": int(user_id)},
        )

    def set_last_login(self, conn: Any, user_id: int, stamp: str) -> None:
        conn.execute(
            text("UPDATE users SET last_login = :stamp WHERE id = :id"),
            {"stamp": stamp, "id": int(user_id)},
        )

    # -- sessions ---------------------------------------------------------------

    def touch_session_used(self, session_id: int, stamp: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text("UPDATE sessions SET last_used_at = :stamp WHERE id = :id"),
                {"stamp": stamp, "id": int(session_id)},
            )

    def revoke_sessions_for_user(self, conn: Any, user_id: int, stamp: str) -> None:
        conn.execute(
            text(
                "UPDATE sessions SET revoked_at = :stamp "
                "WHERE user_id = :id AND revoked_at IS NULL"
            ),
            {"stamp": stamp, "id": int(user_id)},
        )

    def count_revoked_user_sessions(self, conn: Any, user_id: int, stamp: str) -> int:
        result = conn.execute(
            text(
                "UPDATE sessions SET revoked_at = :stamp "
                "WHERE user_id = :id AND revoked_at IS NULL"
            ),
            {"stamp": stamp, "id": int(user_id)},
        )
        return int(result.rowcount or 0)

    def list_user_sessions(self, user_id: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT {_SESSION_LIST_COLUMNS} FROM sessions "
                    "WHERE user_id = :id ORDER BY id"
                ),
                {"id": int(user_id)},
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def insert_session(self, conn: Any, params: dict[str, Any]) -> None:
        conn.execute(
            text(
                "INSERT INTO sessions (user_id, token_hash, expires_at, created_by_ip) "
                "VALUES (:user_id, :token_hash, :expires_at, :ip)"
            ),
            params,
        )

    def session_id_by_hash(self, conn: Any, token_hash: str) -> int | None:
        row = conn.execute(
            text("SELECT id FROM sessions WHERE token_hash = :token_hash"),
            {"token_hash": token_hash},
        ).first()
        return int(row[0]) if row is not None else None

    def revoke_session_by_hash(self, conn: Any, token_hash: str, stamp: str) -> bool:
        result = conn.execute(
            text(
                "UPDATE sessions SET revoked_at = :stamp "
                "WHERE token_hash = :h AND revoked_at IS NULL"
            ),
            {"stamp": stamp, "h": token_hash},
        )
        return int(result.rowcount or 0) > 0

    def session_identifiers(self, conn: Any, token_hash: str) -> tuple[int, int] | None:
        """``(session_id, user_id)`` for the audit trail — never the token."""
        row = conn.execute(
            text("SELECT id, user_id FROM sessions WHERE token_hash = :h"),
            {"h": token_hash},
        ).first()
        return (int(row[0]), int(row[1])) if row is not None else None

    def lookup_session(self, token_hash: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT s.id AS session_id, s.user_id, s.expires_at AS session_expires_at, "
                    "s.revoked_at, u.username, u.display_name, u.role, u.enabled "
                    "FROM sessions s JOIN users u ON u.id = s.user_id "
                    "WHERE s.token_hash = :h"
                ),
                {"h": token_hash},
            ).first()
        return dict(row._mapping) if row is not None else None

    # -- role requests -----------------------------------------------------------

    def insert_role_request(self, params: dict[str, Any]) -> int:
        """Insert a pending request; returns the new id (0 if unavailable).

        Raises ``sqlalchemy.exc.IntegrityError`` on the pending-uniqueness
        constraint — the caller maps it to ``DuplicateRoleRequest``.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                text(
                    "INSERT INTO role_requests "
                    "(user_id, username, requested_role, reason, status, created_at) "
                    "VALUES (:user_id, :username, :requested_role, :reason, 'pending', :created_at)"
                ),
                params,
            )
            return int(result.lastrowid or 0)

    def get_role_request(self, request_id: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT {_ROLE_REQUEST_COLUMNS} FROM role_requests WHERE id = :id"),
                {"id": int(request_id)},
            ).first()
        return dict(row._mapping) if row is not None else None

    def list_role_requests(
        self,
        *,
        user_id: int | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: dict[str, Any] = {"limit": max(1, int(limit))}
        if user_id is not None:
            where.append("user_id = :user_id")
            params["user_id"] = int(user_id)
        if status is not None:
            where.append("status = :status")
            params["status"] = str(status)
        sql = f"SELECT {_ROLE_REQUEST_COLUMNS} FROM role_requests"
        if where:
            sql += f" WHERE {' AND '.join(where)}"
        sql += " ORDER BY id DESC LIMIT :limit"
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).fetchall()
        return [dict(r._mapping) for r in rows]

    def decide_role_request(self, conn: Any, params: dict[str, Any]) -> int:
        """Optimistic decide (``WHERE ... AND status = 'pending'``); returns rowcount."""
        result = conn.execute(
            text(
                "UPDATE role_requests SET status = :status, decided_by = :decided_by, "
                "decided_at = :decided_at, note = :note "
                "WHERE id = :id AND status = 'pending'"
            ),
            params,
        )
        return int(result.rowcount or 0)
