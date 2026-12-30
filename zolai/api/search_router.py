"""
Word search API router.

Mounted under ``/api/v1/search`` (registered **before** the ``server.py`` catch-all):

- ``GET  /api/v1/search?q=...&dir=...&limit=&offset=``  — public word search (ZO↔EN)
- ``POST /api/v1/search``                              — public word search (body)

Both are declared public in rbac.PUBLIC_ROUTES so anonymous reads never 401.
Results are paginated with limit/offset — no unbounded lists.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..data.database import get_manager
from .errors import api_error, internal_http_error

router = APIRouter(prefix="/api/v1", tags=["search"])


class SearchRequest(BaseModel):
    """POST /search body."""
    q: str = Field(..., min_length=1, description="Search term")
    dir: str = Field(default="both", description="zo-en | en-zo | both")
    limit: int = Field(default=20, ge=1, le=100, description="Page size")
    offset: int = Field(default=0, ge=0, description="Page offset")


class SearchResult(BaseModel):
    """One search result."""
    zolai: str
    english: str
    pos: str | None = None
    source: str | None = None
    direction: str  # "zo-en" | "en-zo"


class SearchResponse(BaseModel):
    """Paginated search response."""
    query: str
    dir: str
    items: list[SearchResult]
    limit: int
    offset: int
    total: int
    has_more: bool


def _row_to_result(row: dict[str, Any], direction: str) -> SearchResult:
    return SearchResult(
        zolai=row.get("zolai", row.get("headword", "")),
        english=row.get("english", row.get("translations_clean", row.get("english", ""))),
        pos=row.get("pos"),
        source=row.get("source"),
        direction=direction,
    )


@router.get("/search", response_model=SearchResponse, summary="Word search (GET)")
def search_get(
    q: str = Query(..., min_length=1, description="Search term"),
    dir: str = Query("both", description="zo-en | en-zo | both"),
    limit: int = Query(20, ge=1, le=100, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
) -> SearchResponse:
    """Public word search — GET form. Declared public in rbac.PUBLIC_ROUTES."""
    return _search(q, dir, limit, offset)


@router.post("/search", response_model=SearchResponse, summary="Word search (POST)")
def search_post(body: SearchRequest) -> SearchResponse:
    """Public word search — POST form. Declared public in rbac.PUBLIC_ROUTES."""
    return _search(body.q, body.dir, body.limit, body.offset)


def _search(q: str, dir: str, limit: int, offset: int) -> SearchResponse:
    """Shared search implementation over the dictionary table."""
    if dir not in ("zo-en", "en-zo", "both"):
        raise HTTPException(status_code=400, detail=api_error("bad_direction", "dir must be zo-en, en-zo, or both"))

    mgr = get_manager()
    items: list[SearchResult] = []
    total = 0

    try:
        with mgr.engine.connect() as conn:
            from sqlalchemy import MetaData, Table, func, or_, select

            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            # One predicate feeds both count and page queries. In particular,
            # ``both`` means Zolai OR English, never two chained WHERE clauses.
            predicates = []
            if dir in ("zo-en", "both"):
                predicates.append(table.c.zolai.ilike(f"%{q}%"))
            if dir in ("en-zo", "both"):
                predicates.append(table.c.english_clean.ilike(f"%{q}%"))
            where_clause = or_(*predicates)

            # Count
            count_stmt = select(func.count()).select_from(table).where(where_clause)
            total = conn.execute(count_stmt).scalar_one()

            # Data
            stmt = select(table).where(where_clause).offset(offset).limit(limit)
            rows = conn.execute(stmt).fetchall()

        for row in rows:
            row_dict = dict(row._mapping)
            if dir in ("zo-en", "both"):
                items.append(_row_to_result(row_dict, "zo-en"))
            elif dir in ("en-zo",):
                items.append(_row_to_result(row_dict, "en-zo"))

        # For "both", we may have duplicates; dedupe by zolai+english
        seen: set[tuple[str, str]] = set()
        deduped: list[SearchResult] = []
        for item in items:
            key = (item.zolai.lower(), item.english.lower())
            if key not in seen:
                seen.add(key)
                deduped.append(item)
        items = deduped

    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="search",
            code="search_failed",
            message="The word search could not be completed.",
        ) from exc

    return SearchResponse(
        query=q,
        dir=dir,
        items=items,
        limit=limit,
        offset=offset,
        total=total,
        has_more=(offset + limit) < total,
    )
