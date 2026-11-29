"""Desktop workbench repository — SQL for the offline/desktop browsing API.

Owns every query that used to live inline in ``zolai/api/desktop_router.py``.
The desktop deployment targets a local file store, so a few genuinely
SQLite-only features (page-size pragma, ``NOT GLOB``) stay — each marked and
guarded by the engine check so a misconfigured server deploy degrades loudly
instead of silently.

All connections come from the generic dual-engine layer
(:mod:`zolai.data.db`); the repository never imports a driver.
"""

from __future__ import annotations

from typing import Any

from .. import db

# Canonical Bible book order (66 books, GEN → REV) — the stored abbreviation
# form of the corpus. The desktop reader sorts query rows by this sequence.
BIBLE_BOOK_ORDER = (
    'GEN', 'EXO', 'LEV', 'NUM', 'DEU', 'JOS', 'JDG', 'RUT',
    '1SA', '2SA', '1KI', '2KI', '1CH', '2CH', 'EZR', 'NEH',
    'EST', 'JOB', 'PSA', 'PRO', 'ECC', 'SNG', 'ISA', 'JER',
    'LAM', 'EZK', 'DAN', 'HOS', 'JOL', 'AMO', 'OBA', 'JON',
    'MIC', 'NAM', 'HAB', 'ZEP', 'HAG', 'ZEC', 'MAL',
    'MAT', 'MRK', 'LUK', 'JHN', 'ACT', 'ROM', '1CO', '2CO',
    'GAL', 'EPH', 'PHP', 'COL', '1TH', '2TH', '1TI', '2TI',
    'TIT', 'PHM', 'HEB', 'JAS', '1PE', '2PE', '1JN', '2JN',
    '3JN', 'JUD', 'REV',
)


class TableMissing(ValueError):
    """The requested table is not in the store (router maps it to its 404 shape)."""


class DesktopRepository:
    """Read paths for the desktop workbench.

    ``connector`` (optional) supplies connections — the desktop router injects
    its own ``get_db``, which keeps error-envelope tests and the event-loop
    offload probe pointed at a single seam. Default: the generic layer's
    :func:`zolai.data.db.connect` against the configured store.
    """

    def __init__(self, db_path: Any = None, connector: Any = None) -> None:
        self._db_path = db_path
        self._connector = connector

    def _connect(self) -> Any:
        if self._connector is not None:
            return self._connector()
        return db.connect(self._db_path, timeout=5)

    def table_schema(self, table: str) -> dict[str, Any]:
        """Column schema for ``table``: {table, columns:[{cid,name,type,
        notnull,default_value,pk}]} — raises :class:`TableMissing`."""
        conn = self._connect()
        try:
            if not db.table_exists(conn, table):
                raise TableMissing(table)
            columns = [
                {
                    "cid": info["cid"],
                    "name": info["name"],
                    "type": info["type"],
                    "notnull": bool(info["notnull"]),
                    "default_value": info["dflt_value"],
                    "pk": bool(info["pk"]),
                }
                for info in db.table_info(conn, table)
            ]
        finally:
            conn.close()
        return {"table": table, "columns": columns}

    # -- generic workbench queries -------------------------------------------

    def select_query(self, sql: str) -> dict[str, Any]:
        """Run a read-only ad-hoc SELECT (desktop SQL console)."""
        if not sql.strip().upper().startswith("SELECT"):
            raise ValueError("Only SELECT queries allowed")
        conn = self._connect()
        try:
            cur = conn.execute(sql)
            rows = cur.fetchall()
            columns = [d[0] for d in cur.description] if cur.description else []
            return {"columns": columns, "rows": [list(r) for r in rows], "count": len(rows)}
        finally:
            conn.close()

    def table_counts(self) -> dict[str, int]:
        conn = self._connect()
        try:
            out: dict[str, int] = {}
            for table in db.table_names_ordered(conn):
                try:
                    out[table] = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                except Exception:
                    out[table] = 0
            return out
        finally:
            conn.close()

    def dictionary_coverage(self) -> tuple[int, int]:
        conn = self._connect()
        try:
            total = int(conn.execute("SELECT COUNT(*) FROM dictionary").fetchone()[0])
            my = int(
                conn.execute(
                    "SELECT COUNT(*) FROM dictionary WHERE myanmar IS NOT NULL AND myanmar != ''"
                ).fetchone()[0]
            )
            return total, my
        finally:
            conn.close()

    def database_size_bytes(self) -> int | None:
        """sqlite-only: ``pragma_page_count()``/``pragma_page_size()``.

        Returns ``None`` on PostgreSQL, where file-page math has no meaning —
        the router falls back to a 0 size.
        """
        conn = self._connect()
        try:
            if getattr(conn, "dialect", "sqlite") != "sqlite":
                return None
            return int(conn.execute(
                "SELECT page_count * page_size FROM pragma_page_count(), pragma_page_size()"
            ).fetchone()[0])
        finally:
            conn.close()

    def table_page(
        self, table: str, *, page: int, page_size: int, sort_by: str | None, sort_dir: str
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            if not db.table_exists(conn, table):
                raise TableMissing(table)

            total_rows = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            total_pages = max(1, (total_rows + page_size - 1) // page_size)
            page = max(1, min(page, total_pages))

            sql = f'SELECT * FROM "{table}"'
            if sort_by and sort_by in db.table_columns(conn, table):
                direction = "DESC" if sort_dir.lower() == "desc" else "ASC"
                sql += f' ORDER BY "{sort_by}" {direction}'
            sql += " LIMIT ? OFFSET ?"

            cur = conn.execute(sql, (page_size, (page - 1) * page_size))
            rows = cur.fetchall()
            columns = [c["name"] for c in db.table_info(conn, table)]
            return {
                "table": table,
                "columns": columns,
                "rows": [dict(zip(columns, row)) for row in rows],
                "total_rows": total_rows,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
            }
        finally:
            conn.close()

    def coverage_stats(self) -> dict[str, Any]:
        """Gemini coverage: english/myanmar fill rates over ``dictionary``."""
        conn = self._connect()
        try:
            total = int(conn.execute("SELECT COUNT(*) FROM dictionary").fetchone()[0])
            with_english = int(
                conn.execute(
                    "SELECT COUNT(*) FROM dictionary WHERE english IS NOT NULL AND english != ''"
                ).fetchone()[0]
            )
            with_myanmar = int(
                conn.execute(
                    "SELECT COUNT(*) FROM dictionary WHERE myanmar IS NOT NULL AND myanmar != ''"
                ).fetchone()[0]
            )
        finally:
            conn.close()
        return {
            "total": total,
            "with_english": with_english,
            "with_myanmar": with_myanmar,
            "english_pct": round(with_english / total * 100, 1) if total else 0,
            "myanmar_pct": round(with_myanmar / total * 100, 1) if total else 0,
        }

    def pattern_stats(self) -> tuple[int, dict[str, int]]:
        conn = self._connect()
        try:
            total = int(conn.execute("SELECT COUNT(*) FROM grammar_patterns").fetchone()[0])
            by_function = dict(
                conn.execute(
                    "SELECT function, COUNT(*) FROM grammar_patterns GROUP BY function "
                    "ORDER BY COUNT(*) DESC"
                ).fetchall()
            )
        finally:
            conn.close()
        return total, by_function

    def pattern_samples(self, limit: int) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.execute(
                "SELECT pattern_id, pattern, function, examples, frequency "
                "FROM grammar_patterns ORDER BY frequency DESC LIMIT ?",
                (limit,),
            )
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else []
        finally:
            conn.close()
        return [dict(zip(cols, row)) for row in rows]

    def export_sample(self, table: str, limit: int) -> tuple[int, list[dict[str, Any]]]:
        """Total rows + sample dicts for an export-able table (validated here)."""
        conn = self._connect()
        try:
            if not db.table_exists(conn, table):
                raise TableMissing(table)
            total = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            cur = conn.execute(f'SELECT * FROM "{table}" LIMIT ?', (limit,))
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else []
        finally:
            conn.close()
        return total, [dict(zip(cols, row)) for row in rows]

    def audit_recent(self, limit: int) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                SELECT id, table_name, row_id, field, old_value, new_value, changed_at, reason
                FROM data_audit_log
                ORDER BY changed_at DESC
                LIMIT ?
                """,
                (limit,),
            )
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else []
        finally:
            conn.close()
        return [dict(zip(cols, row)) for row in rows]

    # -- dictionary browse/stats ----------------------------------------------

    def browse_dictionary(
        self, *, limit: int, offset: int, q: str | None, clean: bool
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            where: list[str] = []
            if clean:
                if getattr(conn, "dialect", "sqlite") == "sqlite":
                    # sqlite-only shape: GLOB char class.
                    where.append(
                        "zolai NOT LIKE '-%' AND zolai NOT LIKE '%-%' "
                        "AND english NOT GLOB '*[0-9]*' "
                        "AND myanmar IS NOT NULL AND myanmar != ''"
                    )
                else:
                    where.append(
                        "zolai NOT LIKE '-%' AND zolai NOT LIKE '%-%' "
                        "AND english !~ '[0-9]' "
                        "AND myanmar IS NOT NULL AND myanmar != ''"
                    )
            if q:
                where.append("zolai LIKE ?")

            def clause(extra_and: str = "") -> str:
                return ("WHERE " + " AND ".join(where) + extra_and) if where else ""

            params: list[Any] = [f"{q}%"] if q else []
            sql = (
                "SELECT zolai, english, myanmar, pos, source FROM dictionary "
                f"{clause()} ORDER BY zolai LIMIT ? OFFSET ?"
            )
            cur = conn.execute(sql, (*params, limit, offset))
            rows = cur.fetchall()
            columns = [d[0] for d in cur.description] if cur.description else []

            count_sql = f"SELECT COUNT(*) FROM dictionary {clause()}"
            total = int(conn.execute(count_sql, tuple(params)).fetchone()[0])
            return {
                "results": [dict(zip(columns, row)) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
            }
        finally:
            conn.close()

    def dictionary_stats(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            total = int(conn.execute("SELECT COUNT(*) FROM dictionary").fetchone()[0])
            pos_counts = {
                str(r[0]): int(r[1])
                for r in conn.execute(
                    "SELECT pos, COUNT(*) FROM dictionary GROUP BY pos "
                    "ORDER BY COUNT(*) DESC LIMIT 10"
                ).fetchall()
            }
            my_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM dictionary WHERE myanmar IS NOT NULL AND myanmar != ''"
                ).fetchone()[0]
            )
            en_clean = int(
                conn.execute(
                    "SELECT COUNT(*) FROM dictionary WHERE english IS NOT NULL AND english != ''"
                ).fetchone()[0]
            )
            return {
                "total": total,
                "with_myanmar": my_count,
                "with_english": en_clean,
                "pos_breakdown": pos_counts,
            }
        finally:
            conn.close()

    # -- bible reader -----------------------------------------------------------

    def bible_books(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT book, book_name,
                       COUNT(*) AS verse_count,
                       MIN(chapter) AS min_chapter,
                       MAX(chapter) AS max_chapter
                FROM bible_verses
                GROUP BY book
                """
            ).fetchall()
        finally:
            conn.close()
        order = {abbr: i for i, abbr in enumerate(BIBLE_BOOK_ORDER)}
        books = [
            {
                "abbr": str(r[0]),
                "name": r[1] or r[0],
                "verses": int(r[2]),
                "min_chapter": r[3],
                "max_chapter": r[4],
            }
            for r in rows
        ]
        books.sort(key=lambda b: order.get(b["abbr"], 999))
        return books

    def bible_chapters(self, book: str) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT chapter, COUNT(*) AS verse_count
                FROM bible_verses
                WHERE book = ?
                GROUP BY chapter
                ORDER BY chapter
                """,
                (book,),
            ).fetchall()
        finally:
            conn.close()
        return [{"chapter": r[0], "verses": int(r[1])} for r in rows]

    def bible_verses(
        self, book: str, chapter: int, verse_start: int | None, verse_end: int | None
    ) -> list[dict[str, Any]]:
        select = (
            "SELECT verse, zo_tdb77, zo_tedim2010, en_kJV, myanmar, book_name "
            "FROM bible_verses WHERE book = ? AND chapter = ?"
        )
        params: list[Any] = [book, chapter]
        if verse_start is not None and verse_end is not None:
            select += " AND verse >= ? AND verse <= ?"
            params += [verse_start, verse_end]
        elif verse_start is not None:
            select += " AND verse >= ?"
            params.append(verse_start)
        select += " ORDER BY verse"

        conn = self._connect()
        try:
            rows = conn.execute(select, tuple(params)).fetchall()
        finally:
            conn.close()
        return [
            {
                "verse": r[0],
                "zo_tdb77": r[1] or "",
                "zo_tedim2010": r[2] or "",
                "en_kJV": r[3] or "",
                "myanmar": r[4] or "",
                "book_name": r[5] or book,
            }
            for r in rows
        ]
