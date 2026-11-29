"""Lexicon read API — bilingual word lookup + cursor search.

Mounted under ``/api/v1/lexicon`` (registered **before** the ``server.py``
catch-all).  Both routes are GETs, gated by the frozen ``dataset:read`` scope
(``zolai.api.auth``) and marked cacheable — the lexicon is public linguistic
data that changes rarely:

- ``GET /api/v1/lexicon`` — route index (discovery): the two routes below plus
  the tables behind them, so a bare-prefix probe is content, not a 404.
- ``GET /api/v1/lexicon/{word}`` — exact lookup over ``dictionary`` (ZO→EN)
  and ``dictionary_en_zo`` (EN→ZO).  POS/polysemy come from the L1.3 columns
  **where present** (``pos_canonical`` / ``pos_candidates`` / ``morph_features``
  … — resolved per request against the live schema), plus the stored
  ``syllables`` column when the row carries one.
- ``GET /api/v1/lexicon/search?q=&limit=&cursor=`` — bilingual search with
  cursor pagination in the api-design §4 shape: ``{items, next_cursor,
  has_more}`` (default 50, cap 500).  Because ``id`` values collide across
  the two merged tables (742 live twins), the cursor is an **opaque
  composite** ``"<id>:<table>"`` and the merge keyset is the row value
  ``(id, <own-table>) > (:cid, :ctable)`` — see
  :class:`zolai.data.repositories.lexicon.LexiconRepository`.

All SQL lives in the **repository layer**
(:mod:`zolai.data.repositories.lexicon`), which reads through the generic
dual-engine driver (:mod:`zolai.data.db`) — this router keeps HTTP concerns
only (status codes, cache headers, scope).  Read-only — no writes, no schema
changes.  Errors use the FastAPI ``{"detail": {...}}`` envelope like the rest
of the surface.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from ..data.repositories import get_repository
from ..data.repositories.lexicon import MERGE_TABLES, InvalidCursor
from . import auth

router = APIRouter(
    prefix="/api/v1/lexicon",
    tags=["lexicon"],
    # Read route → frozen dataset:read action (presented key must hold it;
    # absent key keeps the warn-mode dual-accept, strict stays off for GETs).
    dependencies=[Depends(auth.require_scope("dataset:read"))],
)


def _lexicon_repo():
    """Lexicon repository over the configured store."""
    return get_repository("lexicon")


# ---------------------------------------------------------------------------
# GET /api/v1/lexicon  — index/discovery for the bare prefix.
# Declared before /{word} like /search: a client that lands on the bare
# route gets this document instead of being read as a word named "" (core#11).
# ---------------------------------------------------------------------------


@router.get("", summary="Lexicon route index (discovery)")
def lexicon_index(response: Response) -> dict[str, Any]:
    """Describe what ``/api/v1/lexicon`` serves.

    Read-only discovery: tells a client about the two real routes and the
    tables behind them, so an index probe is a 200 with content rather than a
    404 or an accidental ``{word}`` lookup.
    """
    # Immutable surface description → safe to cache briefly.
    response.headers["Cache-Control"] = "public, max-age=60"
    return {
        "name": "lexicon",
        "description": "Bilingual Zolai ↔ English lexicon read API (dataset:read).",
        "routes": [
            {
                "method": "GET",
                "path": "/api/v1/lexicon/search",
                "summary": "Bilingual search with cursor pagination",
                "query": {"q": "string (required)", "limit": "1-500, default 50", "cursor": "opaque '<id>:<table>'"},
            },
            {
                "method": "GET",
                "path": "/api/v1/lexicon/{word}",
                "summary": "Exact lookup in both directions",
                "response_flags": ["found", "zo_en", "en_zo"],
            },
        ],
        "tables": list(MERGE_TABLES),
        "read_only": True,
    }


# ---------------------------------------------------------------------------
# GET /api/v1/lexicon/search  — MUST be declared before /{word} so the static
# path wins over the path parameter (Starlette matches in registration order).
# ---------------------------------------------------------------------------


@router.get("/search", summary="Bilingual lexicon search (cursor paginated)")
def lexicon_search(
    response: Response,
    q: str = Query(..., min_length=1, description="Free-text query (substring, case-insensitive)"),
    limit: int = Query(50, ge=1, le=500, description="Page size (api-design §4: default 50, cap 500)"),
    cursor: str | None = Query(None, description="Opaque composite cursor '<id>:<table>' from next_cursor"),
) -> dict[str, Any]:
    """Search ``dictionary`` + ``dictionary_en_zo``, ranked by graded relevance.

    **Ranking (core#5)** and **merge order** (``-score, id, table``) are the
    repository's contract; ``next_cursor`` is the opaque composite
    ``"<id>:<table>"`` of the last item — hand it back as ``cursor`` (with the
    same ``q``) for the next page.  A malformed or unresolvable cursor is a
    **400**, never a silent restart.
    """
    # Public linguistic data → safe to cache briefly (60 s).
    response.headers["Cache-Control"] = "public, max-age=60"

    cleaned = q.strip()
    try:
        return _lexicon_repo().search(cleaned, limit=limit, cursor=cursor)
    except InvalidCursor:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_cursor",
                "cursor": cursor,
                "expected": "a next_cursor from this query",
            },
        ) from None


# ---------------------------------------------------------------------------
# GET /api/v1/lexicon/{word}
# ---------------------------------------------------------------------------


@router.get("/{word}", summary="Exact bilingual lexicon lookup")
def lexicon_word(word: str, response: Response) -> dict[str, Any]:
    """Look one word up in both directions.

    ``zo_en`` = dictionary rows whose ``zolai`` equals the word (exact first,
    case-insensitive fallback); ``en_zo`` = ``dictionary_en_zo`` headword hits.
    ``found`` is false (HTTP 200) when the word exists nowhere — consumers
    branch on the flag instead of parsing errors.
    """
    # Immutable linguistic facts → cache a little longer than the search.
    response.headers["Cache-Control"] = "public, max-age=300"

    cleaned = word.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail={"error": "empty_word"})

    return _lexicon_repo().word(cleaned)
