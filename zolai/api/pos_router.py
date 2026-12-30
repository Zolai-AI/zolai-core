"""Public, read-only POS registry surface."""

from fastapi import APIRouter

from .admin_router import PosEntryOut, list_pos_entries

router = APIRouter(prefix="/api/v1", tags=["pos"])


@router.get("/pos", response_model=list[PosEntryOut], summary="List POS tags")
def pos_list() -> list[PosEntryOut]:
    """List POS definitions without exposing a write operation."""
    return list_pos_entries()
