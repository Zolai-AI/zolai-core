"""Assistant feedback repository — chat-quality feedback store + stats.

Owns the SQL that used to live inline in ``zolai/api/assistant_router.py``
(anonymous 👍/👎 per chat message + the admin breakdown). Table creation is
portable: timestamps are ISO-8601 TEXT written by the application
(:func:`zolai.shared.clock.stamp`), never an engine-side
``strftime('now')`` default — the workspace storage standard.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from ...shared.clock import stamp
from ..dialect import is_sqlite

_TABLE_DDL_SQLITE = """
CREATE TABLE IF NOT EXISTS assistant_chat_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message TEXT NOT NULL,
    response TEXT NOT NULL,
    mode TEXT NOT NULL,
    retrieval_only INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    score INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    ip_hash TEXT
)
"""

_TABLE_DDL_POSTGRES = """
CREATE TABLE IF NOT EXISTS assistant_chat_feedback (
    id SERIAL PRIMARY KEY,
    message TEXT NOT NULL,
    response TEXT NOT NULL,
    mode TEXT NOT NULL,
    retrieval_only INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    score INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    ip_hash TEXT
)
"""


class AssistantFeedbackRepository:
    """Feedback persistence over the configured store (SQLAlchemy engine)."""

    def __init__(self, engine: Any) -> None:
        self._engine = engine

    def _ensure_table(self, conn) -> None:
        ddl = _TABLE_DDL_SQLITE if is_sqlite(self._engine) else _TABLE_DDL_POSTGRES
        conn.execute(text(ddl))

    def record(
        self,
        *,
        message: str,
        response: str,
        mode: str,
        retrieval_only: bool,
        provider: str,
        model: str,
        score: int,
        ip_hash: str,
    ) -> int:
        """Insert one feedback row; returns the new id."""
        with self._engine.begin() as conn:
            self._ensure_table(conn)
            cursor = conn.execute(
                text(
                    """
                    INSERT INTO assistant_chat_feedback
                    (message, response, mode, retrieval_only, provider, model, score,
                     created_at, ip_hash)
                    VALUES (:message, :response, :mode, :retrieval_only, :provider,
                            :model, :score, :created_at, :ip_hash)
                    """
                ),
                {
                    "message": message,
                    "response": response,
                    "mode": mode,
                    "retrieval_only": 1 if retrieval_only else 0,
                    "provider": provider,
                    "model": model,
                    "score": score,
                    "created_at": stamp(),
                    "ip_hash": ip_hash,
                },
            )
            return int(cursor.lastrowid if cursor.lastrowid else 0)

    def stats(
        self, *, mode: str | None = None, since: str | None = None, limit: int = 100
    ) -> dict[str, Any]:
        """Admin breakdown: overall, recent rows, by mode, by provider, daily (30d).

        ``day`` groups on ``substr(created_at, 1, 10)`` — portable across both
        engines because ``created_at`` is canonical ISO-8601 UTC text — and the
        30-day floor is computed in the application rather than SQL.
        """
        where_clauses: list[str] = []
        params: dict[str, Any] = {"limit": limit}
        if mode:
            where_clauses.append("mode = :mode")
            params["mode"] = mode
        if since:
            where_clauses.append("created_at >= :since")
            params["since"] = since
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        day_floor = (
            datetime.now(timezone.utc) - timedelta(days=30)
        ).isoformat(timespec="seconds")

        with self._engine.connect() as conn:
            self._ensure_table(conn)

            stats = conn.execute(
                text(f"""
                    SELECT
                        COUNT(*) AS total,
                        SUM(CASE WHEN score = 1 THEN 1 ELSE 0 END) AS positive,
                        SUM(CASE WHEN score = -1 THEN 1 ELSE 0 END) AS negative,
                        SUM(CASE WHEN score = 0 THEN 1 ELSE 0 END) AS neutral,
                        COUNT(DISTINCT ip_hash) AS unique_ips
                    FROM assistant_chat_feedback
                    {where_sql}
                """),
                params,
            ).fetchone()

            recent = conn.execute(
                text(f"""
                    SELECT id, message, response, mode, retrieval_only, provider, model,
                           score, created_at, ip_hash
                    FROM assistant_chat_feedback
                    {where_sql}
                    ORDER BY created_at DESC
                    LIMIT :limit
                """),
                params,
            ).fetchall()

            by_mode = conn.execute(
                text("""
                    SELECT mode, COUNT(*) AS count,
                        SUM(CASE WHEN score = 1 THEN 1 ELSE 0 END) AS positive,
                        SUM(CASE WHEN score = -1 THEN 1 ELSE 0 END) AS negative
                    FROM assistant_chat_feedback
                    GROUP BY mode
                """)
            ).fetchall()

            by_provider = conn.execute(
                text("""
                    SELECT provider, model, COUNT(*) AS count,
                        SUM(CASE WHEN score = 1 THEN 1 ELSE 0 END) AS positive,
                        SUM(CASE WHEN score = -1 THEN 1 ELSE 0 END) AS negative
                    FROM assistant_chat_feedback
                    WHERE provider != '' OR model != ''
                    GROUP BY provider, model
                    ORDER BY count DESC
                """)
            ).fetchall()

            daily = conn.execute(
                text("""
                    SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS count,
                        SUM(CASE WHEN score = 1 THEN 1 ELSE 0 END) AS positive,
                        SUM(CASE WHEN score = -1 THEN 1 ELSE 0 END) AS negative
                    FROM assistant_chat_feedback
                    WHERE created_at >= :day_floor
                    GROUP BY substr(created_at, 1, 10)
                    ORDER BY day DESC
                """),
                {"day_floor": day_floor},
            ).fetchall()

        return {
            "summary": {
                "total": stats.total or 0,
                "positive": stats.positive or 0,
                "negative": stats.negative or 0,
                "neutral": stats.neutral or 0,
                "unique_ips": stats.unique_ips or 0,
                "positive_rate": round((stats.positive or 0) / max(stats.total or 1, 1) * 100, 1),
            },
            "by_mode": [
                {"mode": r[0], "count": r[1], "positive": r[2] or 0, "negative": r[3] or 0}
                for r in by_mode
            ],
            "by_provider": [
                {
                    "provider": r[0],
                    "model": r[1],
                    "count": r[2],
                    "positive": r[3] or 0,
                    "negative": r[4] or 0,
                }
                for r in by_provider
            ],
            "recent": [
                {
                    "id": r[0],
                    "message": r[1][:100] + ("..." if len(r[1]) > 100 else ""),
                    "response": r[2][:100] + ("..." if len(r[2]) > 100 else ""),
                    "mode": r[3],
                    "retrieval_only": bool(r[4]),
                    "provider": r[5],
                    "model": r[6],
                    "score": r[7],
                    "created_at": r[8],
                }
                for r in recent
            ],
            "daily_trend": [
                {
                    "day": r[0],
                    "count": r[1],
                    "positive": r[2] or 0,
                    "negative": r[3] or 0,
                }
                for r in daily
            ],
        }
