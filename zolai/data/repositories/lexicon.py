"""Lexicon repository — bilingual lookup + graded-relevance search.

Owns the SQL that used to live in ``zolai/api/lexicon_router.py``.  Reads go
through the generic dual-engine layer (:mod:`zolai.data.db`); column selection
is always intersected with the live schema, so optional L1.3 columns behave
the same on a fresh store and a fully migrated one.

Ranking model (core#5): each hit carries a ``score`` from the tier CASE
expression in :func:`score_sql` — exact primary (1.0), exact secondary (0.9),
primary prefix (0.8), secondary prefix (0.7), contains (0.5).  Pagination is a
keyset over ``(score, id, table)``; the wire cursor stays the opaque
``"<id>:<table>"`` because the cursor row's score is recomputed per query.
"""

from __future__ import annotations

import json
from typing import Any

from .. import db
from .records import escape_like

#: Tables merged by search, in tie-break order ('dictionary' first).
MERGE_TABLES = ("dictionary", "dictionary_en_zo")

#: Lookup columns for the ZO→EN side (L1.3 columns filtered by presence).
ZO_EN_LOOKUP = (
    "zolai",
    "english",
    "pos",
    "source",
    "syllables",
    "syllable_count",
    "pos_canonical",
    "pos_candidates",
    "pos_evidence",
    "morph_features",
    "review_status",
    "confidence",
)

#: Lookup columns for the EN→ZO side (no L1.3 columns on this table).
EN_ZO_LOOKUP = ("headword", "translations", "pos", "source")

#: Text columns searched per table (filtered by presence too).
SEARCH_FIELDS: dict[str, tuple[str, ...]] = {
    "dictionary": ("zolai", "english"),
    "dictionary_en_zo": ("headword", "translations"),
}

#: Columns stored as JSON text and parsed back to JSON on the way out.
_JSON_COLS = frozenset({"pos_candidates", "morph_features", "translations"})

#: ``translations`` on dictionary_en_zo may hold a JSON list *or* plain text —
#: only parse it when it really is JSON (leave the raw string otherwise).
_JSON_COLS_STRICT = frozenset({"pos_candidates", "morph_features"})

_TIER_EXACT_PRIMARY = 1.0
_TIER_EXACT_SECONDARY = 0.9
_TIER_PREFIX_PRIMARY = 0.8
_TIER_PREFIX_SECONDARY = 0.7
_TIER_CONTAINS = 0.5


class InvalidCursor(ValueError):
    """The opaque cursor is malformed or cannot be resolved under this query."""

    def __init__(self, cursor: Any) -> None:
        super().__init__(f"invalid cursor: {cursor!r}")
        self.cursor = cursor


def row_dict(row: Any) -> dict[str, Any]:
    """Dict of a row with JSON-text columns decoded where unambiguous."""
    out: dict[str, Any] = dict(row)
    for col in _JSON_COLS:
        value = out.get(col)
        if not isinstance(value, str):
            continue
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, ValueError):
            if col in _JSON_COLS_STRICT:
                out[col] = None
            continue
        if col in _JSON_COLS_STRICT or isinstance(parsed, (list, dict)):
            out[col] = parsed
    return out


def _present(wanted: tuple[str, ...], available: list[str]) -> list[str]:
    """Intersect ``wanted`` with what the table actually has (L1.3 optional)."""
    return [col for col in wanted if col in available]


def score_sql(search_fields: list[str]) -> str:
    """Tiered relevance CASE for one table's searchable columns."""
    primary = search_fields[0]
    secondary = search_fields[1:]
    parts = [
        "CASE",
        f'WHEN lower("{primary}") = lower(:q_exact) THEN {_TIER_EXACT_PRIMARY}',
    ]
    if secondary:
        ors = " OR ".join(f'lower("{col}") = lower(:q_exact)' for col in secondary)
        parts.append(f"WHEN {ors} THEN {_TIER_EXACT_SECONDARY}")
    parts.append(f'WHEN "{primary}" LIKE :q_prefix ESCAPE \'\\\' THEN {_TIER_PREFIX_PRIMARY}')
    if secondary:
        ors = " OR ".join(f'"{col}" LIKE :q_prefix ESCAPE \'\\\'' for col in secondary)
        parts.append(f"WHEN {ors} THEN {_TIER_PREFIX_SECONDARY}")
    parts.append(f"ELSE {_TIER_CONTAINS} END")
    return " ".join(parts)


def parse_cursor(cursor: str | None) -> tuple[int, str] | None:
    """Parse the opaque composite cursor ``"<id>:<table>"`` (strict).

    Returns ``(id, table)`` or ``None`` when no cursor was sent.  Anything
    malformed — bare ints (ambiguous across the merged tables), unknown table
    names, non-integer ids, wrong arity — raises :class:`InvalidCursor`: the
    cursor is opaque, so a forged one must not silently degrade pagination.
    """
    if cursor is None:
        return None
    parts = cursor.split(":")
    if len(parts) != 2 or parts[1] not in MERGE_TABLES:
        raise InvalidCursor(cursor)
    raw_id, table = parts
    if not raw_id.isdecimal():
        raise InvalidCursor(cursor)
    return int(raw_id), table


class LexiconRepository:
    """Read-only lexicon access over the configured store."""

    def __init__(self, db_path: Any = None) -> None:
        self._db_path = db_path

    def _connect(self) -> Any:
        return db.connect(self._db_path, timeout=10)

    # -- exact lookup ---------------------------------------------------------

    def _lookup(
        self,
        conn: Any,
        table: str,
        wanted: tuple[str, ...],
        where_sql: str,
        params: tuple[Any, ...],
    ) -> list[dict[str, Any]]:
        """Exact-match lookup restricted to the columns the table really has."""
        available = db.table_columns(conn, table)
        if not available:
            return []
        selected = _present(("id",) + wanted, available)
        sql = f"SELECT {', '.join(f'\"{c}\"' for c in selected)} FROM {table} WHERE {where_sql}"
        return [row_dict(row) for row in conn.execute(sql, params)]

    def word(self, cleaned: str) -> dict[str, Any]:
        """Look one word up in both directions (exact first, lower fallback)."""
        conn = self._connect()
        try:
            zo_en = self._lookup(conn, "dictionary", ZO_EN_LOOKUP, "zolai = ?", (cleaned,))
            if not zo_en:
                zo_en = self._lookup(
                    conn, "dictionary", ZO_EN_LOOKUP, "LOWER(zolai) = ?", (cleaned.lower(),)
                )
            en_zo = self._lookup(conn, "dictionary_en_zo", EN_ZO_LOOKUP, "headword = ?", (cleaned,))
            if not en_zo:
                en_zo = self._lookup(
                    conn,
                    "dictionary_en_zo",
                    EN_ZO_LOOKUP,
                    "LOWER(headword) = ?",
                    (cleaned.lower(),),
                )
        finally:
            conn.close()
        return {
            "word": cleaned,
            "found": bool(zo_en or en_zo),
            "zo_en": zo_en,
            "en_zo": en_zo,
        }

    # -- ranked search ---------------------------------------------------------

    def _cursor_score(
        self,
        conn: Any,
        keyset: tuple[int, str],
        cleaned: str,
        prefix: str,
    ) -> float | None:
        """Score of the row a cursor points at, under the *current* query.

        ``None`` means the cursor cannot be resolved at all (row gone, table
        absent) — the caller turns that into the same 400 a forged cursor
        gets, rather than resuming from an invented position.
        """
        cid, table = keyset
        available = db.table_columns(conn, table)
        if not available or "id" not in available:
            return None
        search_fields = _present(SEARCH_FIELDS.get(table, ()), available)
        if not search_fields:
            return None
        sql = f"SELECT {score_sql(search_fields)} AS _score FROM {table} WHERE id = :cid"
        row = conn.execute(sql, {"cid": cid, "q_exact": cleaned, "q_prefix": prefix}).fetchone()
        if row is None or row["_score"] is None:
            return None
        return float(row["_score"])

    def search(
        self, cleaned: str, *, limit: int = 50, cursor: str | None = None
    ) -> dict[str, Any]:
        """Bilingual search over ``MERGE_TABLES``, ranked, keyset paginated.

        Returns the api-design §4 envelope ``{items, next_cursor, has_more}``;
        raises :class:`InvalidCursor` when ``cursor`` cannot be resolved.
        """
        keyset = parse_cursor(cursor)
        pattern = f"%{escape_like(cleaned)}%"
        prefix = f"{escape_like(cleaned)}%"

        conn = self._connect()
        try:
            cursor_score: float | None = None
            if keyset is not None:
                cursor_score = self._cursor_score(conn, keyset, cleaned, prefix)
                if cursor_score is None:
                    raise InvalidCursor(cursor)
            merged: list[dict[str, Any]] = []
            for table in MERGE_TABLES:
                available = db.table_columns(conn, table)
                if not available:
                    continue
                search_fields = _present(SEARCH_FIELDS[table], available)
                if not search_fields:
                    continue
                expr = score_sql(search_fields)
                clauses = [f"{field} LIKE :q_pat ESCAPE '\\'" for field in search_fields]
                where = [f"({' OR '.join(clauses)})"]
                params: dict[str, Any] = {
                    "q_pat": pattern,
                    "q_exact": cleaned,
                    "q_prefix": prefix,
                }
                if keyset is not None:
                    # Score first, then the own-table row value: this table keeps
                    # (id, <own name>) > (cursor id, cursor table).
                    where.append(
                        f"(({expr}) < :cs OR (({expr}) = :cs "
                        f"AND (id, '{table}') > (:cid, :ctable)))"
                    )
                    params.update(cs=cursor_score, cid=keyset[0], ctable=keyset[1])
                selected = _present(
                    ("id",) + tuple(search_fields) + ("pos", "source"), available
                )
                sql = (
                    f"SELECT {', '.join(f'\"{c}\"' for c in selected)}, {expr} AS _score "
                    f"FROM {table} WHERE {' AND '.join(where)} "
                    f"ORDER BY _score DESC, id ASC LIMIT :lim"
                )
                params["lim"] = limit + 1
                for row in conn.execute(sql, params):
                    item = row_dict(row)
                    item["table"] = table
                    merged.append(item)
        finally:
            conn.close()

        # Best score first; (id, table) breaks ties — 'dictionary' < 'dictionary_en_zo'.
        merged.sort(key=lambda item: (-item["_score"], item["id"], item["table"]))
        has_more = len(merged) > limit
        items = merged[:limit]
        next_cursor = f"{items[-1]['id']}:{items[-1]['table']}" if (has_more and items) else None
        for item in items:
            item["score"] = round(float(item.pop("_score")), 4)
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}
