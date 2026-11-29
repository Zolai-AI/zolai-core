"""Record-correction review API — PATCH a whitelisted row, audit the change.

Mounted under ``/api/v1/review/records`` (registered **before** the
``server.py`` catch-all):

``PATCH /api/v1/review/records/{table}/{id}``
    Body ``{corrected_fields: {column: new_value, ...}, reason: "..."}``.
    Scope: ``dataset:edit`` (frozen action vocabulary — ``zolai.api.auth``).

Behaviour (api-design §11 — every mutation emits ``data_audit_log``):

- the table must be in :data:`RECORDS_WHITELIST` (**400** otherwise — same
  whitelist as ``GET /api/v1/records``, so ``*_import`` staging, ``api_keys``
  and ``data_audit_log`` itself can never be corrected here);
- every corrected field must be a real, non-``id`` column of that table
  (**400** otherwise — column names are validated against the live schema
  and values are always bound parameters);
- one ``data_audit_log`` row per written field (old → new, actor + reason);
- ``review_status`` is set to ``reviewed`` **only where the column exists**
  (the L1.3 lexicon tables) — no columns are ever added: tables without it
  are audit-logged only.

Reads and the audit tail live in :mod:`zolai.api.records_router`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..data.repositories import get_repository
from ..data.repositories.records import (
    ColumnNotCorrectable,
    RecordNotFound,
    TableUnavailable,
)
from . import auth
from .records_router import RECORDS_WHITELIST

router = APIRouter(
    prefix="/api/v1/review/records",
    tags=["review"],
    # Mutating route → frozen dataset:edit action.  Non-strict: an absent key
    # keeps the warn-mode dual-accept; a *presented* key must hold the scope.
    dependencies=[Depends(auth.require_scope("dataset:edit"))],
)

#: Value stamped into ``review_status`` where the column exists.
REVIEWED_STATUS = "reviewed"


class RecordCorrectionIn(BaseModel):
    """PATCH /api/v1/review/records/{table}/{id} body."""

    corrected_fields: dict[str, str | int | float | None] = Field(
        ...,
        min_length=1,
        examples=[{"english": "God"}],
        description="column → new value (columns validated against the live schema)",
    )
    reason: str = Field(..., min_length=1, max_length=500, examples=["typo fix"])


def _records_repo():
    """The records repository — SQL/audit writes live in the data layer."""
    return get_repository("records")


def _actor(request: Request) -> str:
    """Audit actor = presented key prefix (never a client-supplied field)."""
    record = getattr(request.state, "api_key", None)
    if record:
        return str(record.get("key_prefix") or record.get("name") or "api-key")
    return "api"


@router.patch("/{table}/{row_id}", summary="Apply a reviewed field correction (writes data_audit_log)")
def correct_record(
    table: str,
    row_id: int,
    body: RecordCorrectionIn,
    request: Request,
) -> dict[str, Any]:
    """Correct fields on one whitelisted row and audit every write."""
    if table not in RECORDS_WHITELIST:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "table_not_allowed",
                "table": table,
                "allowed": sorted(RECORDS_WHITELIST),
            },
        )

    try:
        return _records_repo().apply_correction(
            table,
            row_id,
            body.corrected_fields,
            actor=_actor(request),
            reason=body.reason,
            reviewed_status=REVIEWED_STATUS,
        )
    except TableUnavailable:
        raise HTTPException(
            status_code=500,
            detail={"error": "table_unavailable", "table": table},
        ) from None
    except RecordNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail={"error": "row_not_found", "table": exc.table, "id": exc.row_id},
        ) from None
    except ColumnNotCorrectable as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": "column_not_correctable", "table": exc.table, "field": exc.field},
        ) from None
