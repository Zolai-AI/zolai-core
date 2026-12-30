"""
Admin API router — full control over all linguistic data.

Mounted under ``/api/v1/admin`` (registered **before** the ``server.py`` catch-all).
All routes require the ``admin`` role (``rbac.require_role(ROLE_ADMIN)``).

Surfaces:
- ``GET/POST /api/v1/admin/pos``              — POS registry CRUD
- ``GET/POST /api/v1/admin/dictionary``       — dictionary full CRUD (paginated)
- ``GET/PATCH/DELETE /api/v1/admin/dictionary/{id}`` — single-entry CRUD
- ``GET/POST /api/v1/admin/sentences``        — sentence check list + verify/reject
- ``GET/PATCH /api/v1/admin/sentences/{id}``  — verify/reject a sentence check
- ``GET /api/v1/admin/meaning-selections``    — per-meaning correct-answer votes
- ``GET /api/v1/admin/meaning-feedback``      — per-meaning feedback (address/unaddress)
- ``GET /api/v1/admin/pairs``                 — translation pairs (paginated)
- ``POST /api/v1/admin/pairs``                — add a translation pair
- ``GET /api/v1/admin/tables``                — list all data tables (full DB view)
- ``GET /api/v1/admin/table/{name}``          — read any table rows (paginated)

Public can VIEW all data (read-only via the public dictionary/search/sentences
routes); admin writes everything here.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..data.database import get_manager
from ..shared.clock import stamp
from . import rbac
from .errors import api_error, internal_http_error

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


# ── Request/Response models ──────────────────────────────────────────────

class PosEntryIn(BaseModel):
    tag: str = Field(..., min_length=1, max_length=32, description="POS tag, e.g. 'n'")
    label: str = Field(..., min_length=1, description="Human label, e.g. 'Noun'")
    description: str | None = Field(default=None, description="Description")
    zvs_example: str | None = Field(default=None, description="ZVS 2018 example headword")
    example_gloss: str | None = Field(default=None, description="English gloss of example")
    active: int = Field(default=1, ge=0, le=1, description="Whether the tag is active")


class PosEntryOut(BaseModel):
    id: int | None = None
    tag: str
    label: str
    description: str | None = None
    zvs_example: str | None = None
    example_gloss: str | None = None
    active: int
    created_at: str | None = None
    updated_at: str | None = None


class AdminDictionaryPatch(BaseModel):
    """Explicit dictionary fields accepted by the admin PATCH contract."""

    model_config = ConfigDict(extra="forbid")

    zolai: str | None = Field(default=None, min_length=1)
    english: str | None = Field(default=None, min_length=1)
    english_clean: str | None = None
    myanmar: str | None = None
    pos: str | None = None
    pos_canonical: str | None = None
    ipa: str | None = None
    review_status: str | None = None
    source: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> AdminDictionaryPatch:
        """Reject explicit nulls; omission is the only no-change representation."""
        null_fields = self.model_fields_set & {
            name for name in type(self).model_fields if getattr(self, name) is None
        }
        if null_fields:
            raise ValueError(f"fields may not be null: {', '.join(sorted(null_fields))}")
        return self


class SentenceCheckOut(BaseModel):
    id: int | None = None
    zolai_text: str
    english_text: str | None = None
    direction: str
    zvs_compliant: bool
    sov_valid: bool
    gemini_verdict: str | None = None
    gemini_confidence: float | None = None
    review_status: str
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    reviewer_notes: str | None = None
    source: str
    created_at: str | None = None


class SentenceVerifyIn(BaseModel):
    review_status: str = Field(..., description="verified | rejected")
    reviewer_notes: str | None = Field(default=None, description="Reviewer notes")


class PairIn(BaseModel):
    source: str = Field(..., min_length=1, description="Source sentence")
    target: str = Field(..., min_length=1, description="Target sentence")
    direction: str = Field(default="zo-en", description="zo-en | en-zo")
    reference: str = Field(default="", description="Reference (e.g. Bible verse)")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="Confidence score")


class PairOut(BaseModel):
    id: int | None = None
    source: str
    target: str
    direction: str
    reference: str
    confidence: float


class TableRowsOut(BaseModel):
    table: str
    items: list[dict[str, Any]]
    limit: int
    offset: int
    total: int
    has_more: bool


# ── Helpers ──────────────────────────────────────────────────────────────

def _require_admin_role(record: dict[str, Any] | None) -> None:
    """Explicit admin check (redundant with require_role but clear)."""
    from . import rbac as _rbac
    if not _rbac.has_role(record, _rbac.ROLE_ADMIN):
        raise HTTPException(
            status_code=403,
            detail=api_error("admin_required", "Admin role required"),
        )


def _row_to_pos(row: dict[str, Any]) -> PosEntryOut:
    return PosEntryOut(
        id=row.get("id"),
        tag=row.get("tag", ""),
        label=row.get("label", ""),
        description=row.get("description"),
        zvs_example=row.get("zvs_example"),
        example_gloss=row.get("example_gloss"),
        active=row.get("active", 1),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


def _row_to_sentence(row: dict[str, Any]) -> SentenceCheckOut:
    return SentenceCheckOut(
        id=row.get("id"),
        zolai_text=row.get("zolai_text", ""),
        english_text=row.get("english_text"),
        direction=row.get("direction", "zo-en"),
        zvs_compliant=bool(row.get("zvs_compliant", 0)),
        sov_valid=bool(row.get("sov_valid", 0)),
        gemini_verdict=row.get("gemini_verdict"),
        gemini_confidence=row.get("gemini_confidence"),
        review_status=row.get("review_status", "pending_review"),
        reviewed_by=row.get("reviewed_by"),
        reviewed_at=row.get("reviewed_at"),
        reviewer_notes=row.get("reviewer_notes"),
        source=row.get("source", "api"),
        created_at=row.get("created_at"),
    )


def _row_to_pair(row: dict[str, Any]) -> PairOut:
    return PairOut(
        id=row.get("id"),
        source=row.get("source", ""),
        target=row.get("target", ""),
        direction=row.get("direction", "zo-en"),
        reference=row.get("reference", ""),
        confidence=row.get("confidence", 0.0),
    )


# ── POS registry ─────────────────────────────────────────────────────────

def list_pos_entries() -> list[PosEntryOut]:
    """Read the POS registry for both public and admin routes."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, select

        metadata = MetaData()
        table = Table("pos_entries", metadata, autoload_with=mgr.engine)
        rows = conn.execute(select(table)).fetchall()
    return [_row_to_pos(dict(row._mapping)) for row in rows]


@router.get("/pos", response_model=list[PosEntryOut], summary="List POS tags (admin)")
def admin_pos_list(
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> list[PosEntryOut]:
    """List all POS tags."""
    return list_pos_entries()


@router.post("/pos", response_model=PosEntryOut, summary="Create a POS tag (admin)")
def admin_pos_create(
    body: PosEntryIn,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> PosEntryOut:
    """Create a new POS tag. Admin only."""
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert, select

            metadata = MetaData()
            table = Table("pos_entries", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.tag == body.tag)).first()
            if existing:
                raise HTTPException(
                    status_code=409,
                    detail=api_error("duplicate_tag", f"POS tag '{body.tag}' already exists"),
                )

            result = conn.execute(
                insert(table).values(
                    tag=body.tag,
                    label=body.label,
                    description=body.description or "",
                    zvs_example=body.zvs_example or "",
                    example_gloss=body.example_gloss or "",
                    active=body.active,
                    created_at=stamp(),
                    updated_at=stamp(),
                )
            )
            row_id = result.inserted_primary_key[0]

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="pos_entries",
                    row_id=row_id,
                    field="insert",
                    old_value=None,
                    new_value=body.model_dump_json(),
                    changed_at=stamp(),
                    reason="admin_pos_create",
                )
            )

        return _row_to_pos(
            {
                "id": row_id,
                "tag": body.tag,
                "label": body.label,
                "description": body.description,
                "zvs_example": body.zvs_example,
                "example_gloss": body.example_gloss,
                "active": body.active,
                "created_at": stamp(),
                "updated_at": stamp(),
            }
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="admin.pos.create",
            code="pos_create_failed",
            message="The POS tag could not be created.",
        ) from exc


@router.patch("/pos/{tag}", response_model=PosEntryOut, summary="Update a POS tag (admin)")
def admin_pos_update(
    tag: str,
    body: PosEntryIn,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> PosEntryOut:
    """Update an existing POS tag. Admin only."""
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert, select, update

            metadata = MetaData()
            table = Table("pos_entries", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.tag == tag)).first()
            if not existing:
                raise HTTPException(
                    status_code=404,
                    detail=api_error("tag_not_found", f"POS tag '{tag}' not found"),
                )

            update_data = {
                "label": body.label,
                "description": body.description or "",
                "zvs_example": body.zvs_example or "",
                "example_gloss": body.example_gloss or "",
                "active": body.active,
                "updated_at": stamp(),
            }
            conn.execute(update(table).where(table.c.tag == tag).values(update_data))

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="pos_entries",
                    row_id=existing.id,
                    field="update",
                    old_value=None,
                    new_value=str(update_data),
                    changed_at=stamp(),
                    reason="admin_pos_update",
                )
            )

        return _row_to_pos({**dict(existing._mapping), **update_data})
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="admin.pos.update",
            code="pos_update_failed",
            message="The POS tag could not be updated.",
        ) from exc


# ── Dictionary admin (full CRUD, paginated) ──────────────────────────────

@router.get("/dictionary", response_model=dict[str, Any], summary="List dictionary entries (admin, paginated)")
def admin_dictionary_list(
    limit: int = Query(50, ge=1, le=500, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """Paginated dictionary list for admin — full view of all entries."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, func, select

        metadata = MetaData()
        table = Table("dictionary", metadata, autoload_with=mgr.engine)
        total = conn.execute(select(func.count()).select_from(table)).scalar_one()
        stmt = select(table).offset(offset).limit(limit)
        rows = conn.execute(stmt).fetchall()
    items = [dict(row._mapping) for row in rows]
    return {"items": items, "limit": limit, "offset": offset, "total": total, "has_more": (offset + limit) < total}


@router.get("/dictionary/{entry_id}", response_model=dict[str, Any], summary="Get one dictionary entry (admin)")
def admin_dictionary_get(
    entry_id: int,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """Get a single dictionary entry by ID. Admin only."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, select

        metadata = MetaData()
        table = Table("dictionary", metadata, autoload_with=mgr.engine)
        row = conn.execute(select(table).where(table.c.id == entry_id)).first()
    if not row:
        raise HTTPException(
            status_code=404,
            detail=api_error("entry_not_found", f"Dictionary entry {entry_id} not found"),
        )
    return dict(row._mapping)


@router.patch("/dictionary/{entry_id}", response_model=dict[str, Any], summary="Update a dictionary entry (admin)")
def admin_dictionary_update(
    entry_id: int,
    body: AdminDictionaryPatch,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """Update explicitly allowlisted fields on a dictionary entry. Admin only."""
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

            update_data = body.model_dump(exclude_unset=True)
            if not update_data:
                raise HTTPException(
                    status_code=400,
                    detail=api_error("no_fields", "No updatable fields provided"),
                )
            if "zolai" in update_data:
                from .dictionary_router import _check_zvs_headword

                valid, violations = _check_zvs_headword(str(update_data["zolai"]))
                if not valid:
                    raise HTTPException(
                        status_code=422,
                        detail=api_error(
                            "zvs_violation",
                            "Zolai headword is not ZVS 2018 compliant: "
                            + "; ".join(violations),
                        ),
                    )
            update_data["updated_at"] = stamp()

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
                    reason="admin_dictionary_update",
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
            operation="admin.dictionary.update",
            code="dictionary_update_failed",
            message="The dictionary entry could not be updated.",
        ) from exc


@router.delete("/dictionary/{entry_id}", response_model=dict[str, Any], summary="Delete a dictionary entry (admin)")
def admin_dictionary_delete(
    entry_id: int,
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
                    reason="admin_dictionary_delete",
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
            operation="admin.dictionary.delete",
            code="dictionary_delete_failed",
            message="The dictionary entry could not be deleted.",
        ) from exc


# ── Sentence checks admin ────────────────────────────────────────────────

@router.get("/sentences", response_model=dict[str, Any], summary="List sentence checks (admin, paginated)")
def admin_sentences_list(
    limit: int = Query(50, ge=1, le=500, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
    review_status: str | None = Query(default=None, description="Filter by review_status"),
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """List sentence check results. Admin only.
    Reads from canonical_sentences since sentence_checks is no longer populated.
    Review status is stored in the grammar JSON column.
    """
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, func, select

        metadata = MetaData()
        table = Table("canonical_sentences", metadata, autoload_with=mgr.engine)
        stmt = select(table)
        if review_status:
            # Filter in Python since review_status is in grammar JSON
            pass
        total = conn.execute(select(func.count()).select_from(table)).scalar_one()
        stmt = stmt.order_by(table.c.created_at.desc()).offset(offset).limit(limit)
        rows = conn.execute(stmt).fetchall()

    items = []
    for row in rows:
        grammar = json.loads(row.grammar) if row.grammar else {}
        rs = grammar.get("review_status", "pending_review")
        if review_status and rs != review_status:
            continue
        items.append({
            "id": row.id,
            "zolai_text": row.text,
            "english_text": row.translation,
            "direction": "zo-en",
            "zvs_compliant": False,
            "sov_valid": False,
            "gemini_verdict": None,
            "gemini_confidence": None,
            "review_status": rs,
            "source": row.source_hash,
            "created_at": row.created_at,
        })

    # Paginate after filtering
    items = items[offset : offset + limit]
    return {
        "items": items,
        "limit": limit,
        "offset": offset,
        "total": total,
        "has_more": (offset + limit) < total,
    }


@router.patch("/sentences/{check_id}", response_model=dict[str, Any], summary="Verify/reject a sentence check (admin)")
def admin_sentence_verify(
    check_id: int,
    body: SentenceVerifyIn,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """Verify or reject a sentence check. Admin only."""
    if body.review_status not in ("verified", "rejected"):
        raise HTTPException(
            status_code=400,
            detail=api_error("bad_status", "review_status must be 'verified' or 'rejected'"),
        )

    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert, select, update

            metadata = MetaData()
            table = Table("canonical_sentences", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.id == check_id)).first()
            if not existing:
                raise HTTPException(
                    status_code=404,
                    detail=api_error("check_not_found", f"Sentence check {check_id} not found"),
                )

            # Read current grammar, update review_status, write back
            grammar = json.loads(existing.grammar) if existing.grammar else {}
            grammar["review_status"] = body.review_status
            grammar["reviewed_by"] = "admin"
            grammar["reviewed_at"] = stamp()
            grammar["reviewer_notes"] = body.reviewer_notes or ""

            conn.execute(
                update(table).where(table.c.id == check_id).values(grammar=json.dumps(grammar))
            )

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="canonical_sentences",
                    row_id=check_id,
                    field="review_status",
                    old_value=None,
                    new_value=str(grammar),
                    changed_at=stamp(),
                    reason="admin_sentence_verify",
                )
            )

        return {"success": True, "id": check_id, "review_status": body.review_status}
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="admin.sentence.verify",
            code="sentence_verify_failed",
            message="The sentence check could not be verified/rejected.",
        ) from exc


# ── Meaning selections ───────────────────────────────────────────────────

@router.get("/meaning-selections", response_model=dict[str, Any], summary="List meaning selections (admin)")
def admin_meaning_selections(
    limit: int = Query(50, ge=1, le=500, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
    entry_id: int | None = Query(default=None, description="Filter by entry_id"),
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """List per-meaning correct-answer votes. Admin only."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, func, select

        metadata = MetaData()
        table = Table("meaning_selections", metadata, autoload_with=mgr.engine)
        stmt = select(table)
        if entry_id is not None:
            stmt = stmt.where(table.c.entry_id == entry_id)
        total = conn.execute(select(func.count()).select_from(table).where(
            table.c.entry_id == entry_id if entry_id is not None else True
        )).scalar_one()
        stmt = stmt.offset(offset).limit(limit)
        rows = conn.execute(stmt).fetchall()
    items = [dict(row._mapping) for row in rows]
    return {"items": items, "limit": limit, "offset": offset, "total": total, "has_more": (offset + limit) < total}


# ── Meaning feedback ─────────────────────────────────────────────────────

@router.get("/meaning-feedback", response_model=dict[str, Any], summary="List meaning feedback (admin)")
def admin_meaning_feedback(
    limit: int = Query(50, ge=1, le=500, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
    entry_id: int | None = Query(default=None, description="Filter by entry_id"),
    addressed: int | None = Query(default=None, description="Filter by addressed (0/1)"),
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """List per-meaning free-text feedback. Admin only."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, func, select

        metadata = MetaData()
        table = Table("meaning_feedback", metadata, autoload_with=mgr.engine)
        stmt = select(table)
        if entry_id is not None:
            stmt = stmt.where(table.c.entry_id == entry_id)
        if addressed is not None:
            stmt = stmt.where(table.c.addressed == addressed)
        total = conn.execute(select(func.count()).select_from(table)).scalar_one()
        stmt = stmt.offset(offset).limit(limit)
        rows = conn.execute(stmt).fetchall()
    items = [dict(row._mapping) for row in rows]
    return {"items": items, "limit": limit, "offset": offset, "total": total, "has_more": (offset + limit) < total}


@router.patch(
    "/meaning-feedback/{feedback_id}",
    response_model=dict[str, Any],
    summary="Mark feedback addressed (admin)",
)
def admin_feedback_address(
    feedback_id: int,
    body: dict[str, Any],
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """Mark a feedback item as addressed/unaddressed. Admin only."""
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert, select, update

            metadata = MetaData()
            table = Table("meaning_feedback", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.id == feedback_id)).first()
            if not existing:
                raise HTTPException(
                    status_code=404,
                    detail=api_error("feedback_not_found", f"Feedback {feedback_id} not found"),
                )

            addressed = int(bool(body.get("addressed", True)))
            update_data = {
                "addressed": addressed,
                "addressed_at": stamp() if addressed else None,
                "addressed_by": "admin",
            }
            conn.execute(update(table).where(table.c.id == feedback_id).values(update_data))

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="meaning_feedback",
                    row_id=feedback_id,
                    field="address",
                    old_value=None,
                    new_value=str(update_data),
                    changed_at=stamp(),
                    reason="admin_feedback_address",
                )
            )

        return {"success": True, "id": feedback_id, "addressed": addressed}
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="admin.feedback.address",
            code="feedback_address_failed",
            message="The feedback item could not be updated.",
        ) from exc


# ── Translation pairs admin ──────────────────────────────────────────────

@router.get("/pairs", response_model=dict[str, Any], summary="List translation pairs (admin, paginated)")
def admin_pairs_list(
    limit: int = Query(50, ge=1, le=500, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
    direction: str | None = Query(default=None, description="Filter by direction"),
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """List translation pairs. Admin only."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, func, select

        metadata = MetaData()
        table = Table("translations", metadata, autoload_with=mgr.engine)
        stmt = select(table)
        if direction:
            stmt = stmt.where(table.c.direction == direction)
        total = conn.execute(select(func.count()).select_from(table).where(
            table.c.direction == direction if direction else True
        )).scalar_one()
        stmt = stmt.offset(offset).limit(limit)
        rows = conn.execute(stmt).fetchall()
    items = [_row_to_pair(dict(row._mapping)) for row in rows]
    return {
        "items": items,
        "limit": limit,
        "offset": offset,
        "total": total,
        "has_more": (offset + limit) < total,
    }


@router.post("/pairs", response_model=PairOut, summary="Add a translation pair (admin)")
def admin_pair_add(
    body: PairIn,
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> PairOut:
    """Add a translation pair. Admin only."""
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert

            metadata = MetaData()
            table = Table("translations", metadata, autoload_with=mgr.engine)

            result = conn.execute(
                insert(table).values(
                    source=body.source,
                    target=body.target,
                    direction=body.direction,
                    reference=body.reference,
                    confidence=body.confidence,
                )
            )
            row_id = result.inserted_primary_key[0]

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="translations",
                    row_id=row_id,
                    field="insert",
                    old_value=None,
                    new_value=body.model_dump_json(),
                    changed_at=stamp(),
                    reason="admin_pair_add",
                )
            )

        return _row_to_pair(
            {
                "id": row_id,
                "source": body.source,
                "target": body.target,
                "direction": body.direction,
                "reference": body.reference,
                "confidence": body.confidence,
            }
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="admin.pair.add",
            code="pair_add_failed",
            message="The translation pair could not be added.",
        ) from exc


# ── Full DB view (admin) ─────────────────────────────────────────────────

_ALLOWED_TABLES = {
    "dictionary", "dictionary_en_zo", "pos_entries", "sentence_checks",
    "meaning_selections", "meaning_feedback", "translations",
    "vocabulary", "bible_verses", "grammar_patterns", "phrases",
}


@router.get("/tables", response_model=dict[str, Any], summary="List all data tables (admin)")
def admin_tables_list(
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> dict[str, Any]:
    """List all user tables in the database. Admin only — full DB view."""
    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import text as _sa_text
        rows = conn.execute(
            _sa_text(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ).fetchall()
    tables = [row[0] for row in rows]
    return {"tables": tables, "count": len(tables), "allowed": sorted(_ALLOWED_TABLES)}


@router.get("/table/{table_name}", response_model=TableRowsOut, summary="Read any table rows (admin)")
def admin_table_read(
    table_name: str,
    limit: int = Query(50, ge=1, le=500, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
    _key: dict = Depends(rbac.require_role(rbac.ROLE_ADMIN)),
) -> TableRowsOut:
    """Read rows from any table. Admin only — full DB view.

    Only tables in the allowed set may be read.
    """
    if table_name not in _ALLOWED_TABLES:
        raise HTTPException(
            status_code=404,
            detail=api_error("table_not_allowed", f"Table '{table_name}' is not in the admin read set"),
        )

    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, func, select

        metadata = MetaData()
        table = Table(table_name, metadata, autoload_with=mgr.engine)
        total = conn.execute(select(func.count()).select_from(table)).scalar_one()
        stmt = select(table).offset(offset).limit(limit)
        rows = conn.execute(stmt).fetchall()
    items = [dict(row._mapping) for row in rows]
    return TableRowsOut(
        table=table_name,
        items=items,
        limit=limit,
        offset=offset,
        total=total,
        has_more=(offset + limit) < total,
    )
