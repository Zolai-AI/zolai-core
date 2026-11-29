"""Records repository — whitelisted reads + audited corrections of the store.

Owns the SQL that used to live in ``zolai/api/records_router.py`` and
``zolai/api/record_review_router.py`` (both opened raw SQLite connections).
Access goes through the generic dual-engine layer (:mod:`zolai.data.db`), so
the API surface behaves identically on SQLite and PostgreSQL deployments.

Layering: routers keep HTTP concerns (status codes, scope enforcement); this
repository keeps data concerns (whitelisted projection, keyset pagination,
audit writes).  Column names in emitted SQL always come from the live schema
(:func:`zolai.data.db.table_columns`), never from the caller.
"""

from __future__ import annotations

from typing import Any

from ...shared.clock import stamp
from .. import db


class RecordsError(Exception):
    """Base for repository-level failures the router maps to HTTP."""


class TableUnavailable(RecordsError):
    """Whitelisted table is missing (or lost every searchable column)."""


class RecordNotFound(RecordsError):
    """The requested row id does not exist in ``table``."""

    def __init__(self, table: str, row_id: Any) -> None:
        super().__init__(f"{table}#{row_id} not found")
        self.table = table
        self.row_id = row_id


class ColumnNotCorrectable(RecordsError):
    """Requested field is ``id`` or not a live column of the table."""

    def __init__(self, table: str, field: str) -> None:
        super().__init__(f"{table}.{field} is not correctable")
        self.table = table
        self.field = field


def escape_like(term: str) -> str:
    """Escape LIKE wildcards in user input (paired with ``ESCAPE '\\'``)."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class RecordsRepository:
    """Short-lived, one-per-request connections to the configured store."""

    def __init__(self, db_path: Any = None) -> None:
        self._db_path = db_path

    def _connect(self) -> Any:
        return db.connect(self._db_path, timeout=10)

    # -- introspection ------------------------------------------------------

    def columns(self, table: str, conn: Any | None = None) -> list[str]:
        """Live column names of ``table`` (empty when the table does not exist)."""
        if conn is not None:
            return db.table_columns(conn, table)
        conn = self._connect()
        try:
            return db.table_columns(conn, table)
        finally:
            conn.close()

    # -- reads --------------------------------------------------------------

    def list_page(
        self,
        table: str,
        *,
        search_fields: tuple[str, ...],
        redacted: tuple[str, ...] = (),
        q: str | None = None,
        cursor: int | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """One page of ``table``, ascending id, keyset-paginated by ``cursor``.

        Projects only live, non-redacted columns — a redacted column never
        leaves the store, so no page can carry it and a column added tomorrow
        cannot join the payload by accident.
        """
        conn = self._connect()
        try:
            available = db.table_columns(conn, table)
            if not available:
                raise TableUnavailable(table)

            where: list[str] = []
            params: list[Any] = []
            if cursor is not None:
                where.append("id > ?")
                params.append(cursor)
            if q is not None:
                fields = [field for field in search_fields if field in available]
                if not fields:
                    raise TableUnavailable(table)
                pattern = f"%{escape_like(q.strip())}%"
                clauses = [f"{field} LIKE ? ESCAPE '\\'" for field in fields]
                where.append(f"({' OR '.join(clauses)})")
                params.extend([pattern] * len(fields))

            projected = [column for column in available if column not in redacted]
            sql = f"SELECT {', '.join(projected)} FROM \"{table}\""
            if where:
                sql += f" WHERE {' AND '.join(where)}"
            sql += " ORDER BY id ASC LIMIT ?"
            params.append(limit + 1)

            rows = [dict(row) for row in conn.execute(sql, params)]
        finally:
            conn.close()

        has_more = len(rows) > limit
        items = rows[:limit]
        next_cursor = str(items[-1]["id"]) if (has_more and items) else None
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

    def audit_page(
        self,
        *,
        table: str | None = None,
        row_id: int | None = None,
        cursor: int | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Tail ``data_audit_log`` newest-first; ``cursor`` walks further back."""
        where: list[str] = []
        params: list[Any] = []
        if table is not None:
            where.append("table_name = ?")
            params.append(table)
        if row_id is not None:
            where.append("row_id = ?")
            params.append(row_id)
        if cursor is not None:
            where.append("id < ?")
            params.append(cursor)

        sql = "SELECT * FROM data_audit_log"
        if where:
            sql += f" WHERE {' AND '.join(where)}"
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit + 1)

        conn = self._connect()
        try:
            rows = [dict(row) for row in conn.execute(sql, params)]
        finally:
            conn.close()

        has_more = len(rows) > limit
        items = rows[:limit]
        next_cursor = str(items[-1]["id"]) if (has_more and items) else None
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

    def get_row(self, table: str, row_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(f'SELECT * FROM "{table}" WHERE id = ?', (row_id,)).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    # -- audited correction --------------------------------------------------

    def apply_correction(
        self,
        table: str,
        row_id: int,
        corrected_fields: dict[str, Any],
        *,
        actor: str,
        reason: str,
        reviewed_status: str = "reviewed",
    ) -> dict[str, Any]:
        """Correct whitelisted fields on one row, auditing every write.

        Unknown names and ``id`` are rejected against the live schema before
        anything is written.  ``review_status`` is stamped only where the
        column already exists — this method never ALTERs a table.
        """
        conn = self._connect()
        try:
            cols = db.table_columns(conn, table)
            if not cols:
                raise TableUnavailable(table)

            row = conn.execute(f'SELECT * FROM "{table}" WHERE id = ?', (row_id,)).fetchone()
            if row is None:
                raise RecordNotFound(table, row_id)

            updates: dict[str, Any] = {}
            for field, value in corrected_fields.items():
                if field == "id" or field not in cols:
                    raise ColumnNotCorrectable(table, field)
                updates[field] = value

            if "review_status" in cols and "review_status" not in updates:
                if row["review_status"] != reviewed_status:
                    updates["review_status"] = reviewed_status

            changed_at = stamp()
            note = f"record_review by {actor}: {reason}"

            try:
                for field, value in updates.items():
                    conn.execute(
                        f'UPDATE "{table}" SET "{field}" = ? WHERE id = ?',
                        (value, row_id),
                    )
                    conn.execute(
                        "INSERT INTO data_audit_log "
                        "(table_name, row_id, field, old_value, new_value, changed_at, reason) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            table,
                            row_id,
                            field,
                            _audit_value(row[field]),
                            _audit_value(value),
                            changed_at,
                            note,
                        ),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

            final_status = (
                updates.get("review_status")
                if "review_status" in updates
                else (row["review_status"] if "review_status" in cols else None)
            )
            return {
                "table": table,
                "id": row_id,
                "updated_fields": sorted(updates),
                "review_status": final_status,
                "audit_rows": len(updates),
            }
        finally:
            conn.close()


def _audit_value(value: Any) -> str | None:
    """data_audit_log old/new values are TEXT — None stays NULL."""
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)


#: Soft-delete surface for the dictionary family: table → primary-key column.
#: (The observer/CLI ``DELETE /dictionary/delete`` route — the SQL belongs to
#: this repository; the HTTP shape stays in the router.)
DICTIONARY_TABLES: tuple[tuple[str, str], ...] = (
    ("dictionary", "zolai"),
    ("dictionary_en_zo", "english"),
    ("dictionary_import", "zolai"),
    ("dictionary_en_zo_import", "english"),
)


class DictionaryDeleteRepository(RecordsRepository):
    """Soft delete of one word across the dictionary tables, fully audited.

    Writes two ``data_audit_log`` rows per affected table (``is_deleted`` and
    ``deleted_by``) inside one transaction — every mutation emits audit
    (api-design §11).
    """

    def soft_delete_word(
        self, word: str, *, deleted_by: str = "api_user", reason: str = "api_delete"
    ) -> dict[str, Any]:
        now = stamp()
        deleted_by_id = f"{deleted_by}@{now[:19].replace('-', '').replace(':', '').replace('T', '')}"
        results: dict[str, Any] = {
            "word": word,
            "deleted_by": deleted_by,
            "deleted_at": now,
            "tables_affected": [],
        }

        conn = self._connect()
        try:
            for table, pk_col in DICTIONARY_TABLES:
                pk_name = "zolai" if "dictionary" in table and "en_zo" not in table else "english"
                existing = conn.execute(
                    f'SELECT * FROM "{table}" WHERE "{pk_name}" = ?', (word,)
                ).fetchone()
                if existing is None:
                    continue

                conn.execute(
                    "INSERT INTO data_audit_log (table_name, row_id, field, old_value, new_value, changed_at, reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (table, 0, "is_deleted", "0", "1", now, f"{reason} by {deleted_by}"),
                )
                conn.execute(
                    "INSERT INTO data_audit_log (table_name, row_id, field, old_value, new_value, changed_at, reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (table, 0, "deleted_by", "", deleted_by_id, now, f"{reason} by {deleted_by}"),
                )
                cur = conn.execute(
                    f'UPDATE "{table}" SET is_deleted = 1, deleted_at = ? WHERE "{pk_col}" = ?',
                    (now, word),
                )
                rows_affected = int(cur.rowcount or 0)
                if rows_affected > 0:
                    results["tables_affected"].append(
                        {"table": table, "rows_affected": rows_affected, "primary_key": word}
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        total_affected = sum(t["rows_affected"] for t in results["tables_affected"])
        results["success"] = total_affected > 0
        results["total_rows_affected"] = total_affected
        return results
