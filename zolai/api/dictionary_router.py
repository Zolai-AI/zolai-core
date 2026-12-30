"""
Dictionary API router — Zolai↔English dictionary surface.

Mounted under ``/api/v1/dictionary`` (registered **before** the
``server.py`` catch-all):

- ``GET  /api/v1/dictionary/search?q=...&dir=...&limit=...``  — public word search
- ``GET  /api/v1/dictionary/word/{word}``                     — public exact lookup
- ``GET  /api/v1/dictionary/list?limit=&offset=``             — public paginated list
- ``POST /api/v1/dictionary/add``                             — admin write (require_role admin)
- ``PUT  /api/v1/dictionary/{id}``                            — admin write (require_role admin)
- ``DELETE /api/v1/dictionary/{id}``                          — admin write (require_role admin)

All Zolai headwords are validated against ZVS 2018 before write.
New entries carry ``review_status='pending_review'`` — never auto-verified.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..data.database import get_manager
from ..shared.clock import stamp
from . import rbac
from .errors import api_error, internal_http_error

router = APIRouter(prefix="/api/v1/dictionary", tags=["dictionary"])


# ── Request/Response models ──────────────────────────────────────────────

class DictionarySearchIn(BaseModel):
    """Body for POST dictionary search."""
    q: str = Field(..., min_length=1, description="Search term")
    dir: str = Field(default="both", description="zo-en | en-zo | both")
    limit: int = Field(default=20, ge=1, le=100, description="Page size")
    offset: int = Field(default=0, ge=0, description="Page offset")


class DictionaryEntryOut(BaseModel):
    """A single dictionary entry returned to the client."""
    id: int | None = None
    zolai: str
    english: str
    english_clean: str | None = None
    myanmar: str | None = None
    pos: str | None = None
    pos_canonical: str | None = None
    ipa: str | None = None
    review_status: str | None = None
    source: str | None = None
    confidence: float | None = None


class DictionaryListOut(BaseModel):
    """Paginated dictionary list response."""
    items: list[DictionaryEntryOut]
    limit: int
    offset: int
    total: int
    has_more: bool


class DictionaryAddIn(BaseModel):
    """Body for adding a new dictionary entry (admin)."""
    zolai: str = Field(..., min_length=1, description="Zolai headword (ZVS 2018)")
    english: str = Field(..., min_length=1, description="English translation")
    english_clean: str | None = Field(default=None, description="Short clean translation")
    myanmar: str | None = Field(default=None, description="Myanmar translation")
    pos: str = Field(default="", description="Part of speech tag")
    source: str = Field(default="api_add", description="Source identifier")


class DictionaryUpdateIn(BaseModel):
    """Body for updating a dictionary entry (admin)."""
    english: str | None = Field(default=None, min_length=1)
    english_clean: str | None = Field(default=None)
    myanmar: str | None = Field(default=None)
    pos: str | None = Field(default=None)
    review_status: str | None = Field(default=None)
    ipa: str | None = Field(default=None)


# ── Helpers ──────────────────────────────────────────────────────────────

def _row_to_entry(row: dict[str, Any]) -> DictionaryEntryOut:
    return DictionaryEntryOut(
        id=row.get("id"),
        zolai=row.get("zolai", ""),
        english=row.get("english", ""),
        english_clean=row.get("english_clean"),
        myanmar=row.get("myanmar"),
        pos=row.get("pos"),
        pos_canonical=row.get("pos_canonical"),
        ipa=row.get("ipa"),
        review_status=row.get("review_status"),
        source=row.get("source"),
        confidence=row.get("confidence"),
    )


def _check_zvs_headword(zolai: str) -> tuple[bool, list[str]]:
    """Validate a Zolai headword against ZVS 2018. Returns (ok, violations)."""
    from ..zvs import validate

    report = validate(zolai, source="api:dictionary")
    return bool(report.get("is_compliant", False)), [
        f"{v[0]} → {v[1]}" for v in report.get("violations", [])
    ]


# ── Routes ───────────────────────────────────────────────────────────────

@router.get("/search", response_model=DictionaryListOut, summary="Search dictionary (ZO↔EN)")
def dictionary_search(
    q: str = Query(..., min_length=1, description="Search term"),
    dir: str = Query("both", description="zo-en | en-zo | both"),
    limit: int = Query(20, ge=1, le=100, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
) -> DictionaryListOut:
    """Public word search across the dictionary table.

    Paginated with ``limit``/``offset``.  No unbounded lists.
    """
    if dir not in ("zo-en", "en-zo", "both"):
        raise HTTPException(status_code=400, detail=api_error("bad_direction", "dir must be zo-en, en-zo, or both"))

    mgr = get_manager()
    items: list[DictionaryEntryOut] = []
    total = 0

    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, func, or_, select

        metadata = MetaData()
        table = Table("dictionary", metadata, autoload_with=mgr.engine)

        # Count query
        count_stmt = select(func.count()).select_from(table)
        if dir in ("zo-en", "both"):
            count_stmt = count_stmt.where(table.c.zolai.ilike(f"%{q}%"))
        if dir in ("en-zo", "both"):
            if dir == "both":
                count_stmt = count_stmt.where(
                    or_(table.c.zolai.ilike(f"%{q}%"), table.c.english_clean.ilike(f"%{q}%"))
                )
            else:
                count_stmt = count_stmt.where(table.c.english_clean.ilike(f"%{q}%"))
        total = conn.execute(count_stmt).scalar_one()

        # Data query
        stmt = select(table)
        if dir in ("zo-en", "both"):
            stmt = stmt.where(table.c.zolai.ilike(f"%{q}%"))
        if dir in ("en-zo", "both"):
            if dir == "both":
                stmt = stmt.where(
                    or_(table.c.zolai.ilike(f"%{q}%"), table.c.english_clean.ilike(f"%{q}%"))
                )
            else:
                stmt = stmt.where(table.c.english_clean.ilike(f"%{q}%"))
        stmt = stmt.offset(offset).limit(limit)
        rows = conn.execute(stmt).fetchall()

    items = [_row_to_entry(dict(row._mapping)) for row in rows]

    return DictionaryListOut(
        items=items,
        limit=limit,
        offset=offset,
        total=total,
        has_more=(offset + limit) < total,
    )


@router.get("/word/{word}", response_model=DictionaryEntryOut, summary="Exact Zolai headword lookup")
def dictionary_word(word: str) -> DictionaryEntryOut:
    """Public exact Zolai headword lookup."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, select

        metadata = MetaData()
        table = Table("dictionary", metadata, autoload_with=mgr.engine)
        stmt = select(table).where(table.c.zolai == word).limit(1)
        row = conn.execute(stmt).first()
    if not row:
        raise HTTPException(
            status_code=404,
            detail=api_error("word_not_found", f"'{word}' not found in Zolai dictionary"),
        )
    return _row_to_entry(dict(row._mapping))


@router.get("/list", response_model=DictionaryListOut, summary="Paginated dictionary list")
def dictionary_list(
    limit: int = Query(20, ge=1, le=100, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
) -> DictionaryListOut:
    """Public paginated dictionary list."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, func, select

        metadata = MetaData()
        table = Table("dictionary", metadata, autoload_with=mgr.engine)
        total = conn.execute(select(func.count()).select_from(table)).scalar_one()
        stmt = select(table).offset(offset).limit(limit)
        rows = conn.execute(stmt).fetchall()
    items = [_row_to_entry(dict(row._mapping)) for row in rows]
    return DictionaryListOut(
        items=items,
        limit=limit,
        offset=offset,
        total=total,
        has_more=(offset + limit) < total,
    )


@router.post("/add", response_model=dict[str, Any], summary="Add a dictionary entry (admin)")
def dictionary_add(
    body: DictionaryAddIn,
    request: Request,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """Add a new dictionary entry. Admin only.

    Validates the Zolai headword against ZVS 2018 before writing.
    The entry is created with ``review_status='pending_review'`` — never auto-verified.
    """
    # ZVS 2018 validation on headword
    ok, violations = _check_zvs_headword(body.zolai)
    if not ok:
        raise HTTPException(
            status_code=422,
            detail=api_error("zvs_violation", f"ZVS 2018 violation: {'; '.join(violations)}"),
        )

    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert, select

            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            # Check for existing headword + source
            existing = conn.execute(
                select(table).where(
                    table.c.zolai == body.zolai,
                    table.c.source == body.source,
                )
            ).first()
            if existing:
                raise HTTPException(
                    status_code=409,
                    detail=api_error(
                        "duplicate_entry",
                        f"Entry '{body.zolai}' already exists for source '{body.source}'",
                    ),
                )

            result = conn.execute(
                insert(table).values(
                    zolai=body.zolai,
                    english=body.english,
                    english_clean=body.english_clean or "",
                    myanmar=body.myanmar or "",
                    pos=body.pos,
                    source=body.source,
                    review_status="pending_review",
                    created_at=stamp(),
                )
            )
            entry_id = result.inserted_primary_key[0]

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="dictionary",
                    row_id=entry_id,
                    field="insert",
                    old_value=None,
                    new_value=body.model_dump_json(),
                    changed_at=stamp(),
                    reason="dictionary_add",
                )
            )

        return {"success": True, "id": entry_id, "word": body.zolai, "review_status": "pending_review"}
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="dictionary.add",
            code="dictionary_add_failed",
            message="The dictionary entry could not be added. Retry with a valid ZVS 2018 headword.",
        ) from exc


@router.put("/{entry_id}", response_model=dict[str, Any], summary="Update a dictionary entry (admin)")
def dictionary_update(
    entry_id: int,
    body: DictionaryUpdateIn,
    request: Request,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """Update a dictionary entry field(s). Admin only."""
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert, select, update

            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.id == entry_id)).first()
            if not existing:
                raise HTTPException(
                    status_code=404,
                    detail=api_error("entry_not_found", f"Dictionary entry {entry_id} not found"),
                )

            update_data: dict[str, Any] = {}
            if body.english is not None:
                update_data["english"] = body.english
            if body.english_clean is not None:
                update_data["english_clean"] = body.english_clean
            if body.myanmar is not None:
                update_data["myanmar"] = body.myanmar
            if body.pos is not None:
                update_data["pos"] = body.pos
            if body.review_status is not None:
                update_data["review_status"] = body.review_status
            if body.ipa is not None:
                update_data["ipa"] = body.ipa
            update_data["updated_at"] = stamp()

            if not update_data:
                raise HTTPException(
                    status_code=400,
                    detail=api_error("no_fields", "No fields to update"),
                )

            conn.execute(update(table).where(table.c.id == entry_id).values(update_data))

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="dictionary",
                    row_id=entry_id,
                    field="update",
                    old_value=None,
                    new_value=str(update_data),
                    changed_at=stamp(),
                    reason="dictionary_update",
                )
            )

        return {"success": True, "id": entry_id, "updated": list(update_data.keys())}
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="dictionary.update",
            code="dictionary_update_failed",
            message="The dictionary entry could not be updated.",
        ) from exc


@router.delete("/{entry_id}", response_model=dict[str, Any], summary="Delete a dictionary entry (admin)")
def dictionary_delete(
    entry_id: int,
    request: Request,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """Soft-delete a dictionary entry. Admin only."""
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert, select, update

            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.id == entry_id)).first()
            if not existing:
                raise HTTPException(
                    status_code=404,
                    detail=api_error("entry_not_found", f"Dictionary entry {entry_id} not found"),
                )

            conn.execute(
                update(table)
                .where(table.c.id == entry_id)
                .values(review_status="deleted", updated_at=stamp())
            )

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="dictionary",
                    row_id=entry_id,
                    field="soft_delete",
                    old_value=None,
                    new_value=None,
                    changed_at=stamp(),
                    reason="dictionary_delete",
                )
            )

        return {"success": True, "id": entry_id, "review_status": "deleted"}
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="dictionary.delete",
            code="dictionary_delete_failed",
            message="The dictionary entry could not be deleted.",
        ) from exc
