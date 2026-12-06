"""
IPA↔Zolai/Tedim (CTD) bridge API.

Provides endpoints for converting between International Phonetic Alphabet (IPA)
transcription and Zolai/Tedim orthography, plus per-word IPA storage and
lookup on the ``dictionary`` table.

Routes:
    GET  /api/v1/ipa/health              — service health check
    POST /api/v1/ipa/to-zolai            — IPA → Zolai orthography
    POST /api/v1/ipa/to-ipa              — Zolai orthography → IPA
    POST /api/v1/ipa/round-trip          — IPA → Zolai → IPA round-trip stability check
    GET  /api/v1/ipa/maps/consonants     — IPA → Zolai consonant mapping table
    GET  /api/v1/ipa/maps/vowels         — IPA → Zolai vowel mapping table
    GET  /api/v1/ipa/maps/tones          — IPA tone → Zolai tone-number mapping table
    GET  /api/v1/ipa/words               — list word + IPA pairs (cursor paginated, optional q filter)
    GET  /api/v1/ipa/word/{word}         — get IPA transcription for a word
    PUT  /api/v1/ipa/word/{word}         — set / correct IPA transcription for a word (scope-gated)
    POST /api/v1/ipa/word/{word}/from-zolai — auto-generate IPA from Zolai orthography via the bridge
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from zolai.ipa.bridge import (
    IPA_TO_ZOLAI_TONES,
    IPA_ZOLAI_MAP,
    ipa_to_zolai,
    round_trip_ipa_zolai,
    zolai_to_ipa,
)

from ..api.auth import require_scope
from ..data.database import get_manager

router = APIRouter(prefix="/api/v1/ipa", tags=["ipa"])


# ---------------------------------------------------------------------------
# Request/Response models
# ---------------------------------------------------------------------------

class IPAToZolaiRequest(BaseModel):
    ipa: str = Field(..., description="IPA transcription string", min_length=1)
    apply_tones: bool = Field(
        default=True,
        description="Whether to append tone numbers after syllables",
    )


class IPAToZolaiResponse(BaseModel):
    zolai: str = Field(..., description="Zolai/Tedim orthography")
    input: str = Field(..., description="Original IPA input")
    unmapped: list[str] = Field(
        default_factory=list,
        description="IPA segments that could not be mapped",
    )


class ZolaiToIPARequest(BaseModel):
    text: str = Field(..., description="Zolai/Tedim orthography string", min_length=1)
    include_tones: bool = Field(
        default=False,
        description="Whether to include IPA tone marks for tone digits",
    )


class ZolaiToIPAResponse(BaseModel):
    ipa: str = Field(..., description="IPA transcription")
    input: str = Field(..., description="Original Zolai input")
    unmapped: list[str] = Field(
        default_factory=list,
        description="Zolai segments that could not be mapped",
    )


class RoundTripRequest(BaseModel):
    ipa: str = Field(..., description="IPA transcription string", min_length=1)


class RoundTripResponse(BaseModel):
    ipa: str = Field(..., description="Original IPA input")
    zolai: str = Field(..., description="Intermediate Zolai orthography")
    round_tripped_ipa: str = Field(..., description="IPA after round-trip")
    is_stable: bool = Field(
        ...,
        description="Whether round-trip preserves the IPA (ignoring tones/length)",
    )


# ---------------------------------------------------------------------------
# Request/Response models (per-word IPA storage)
# ---------------------------------------------------------------------------


class IPAWordPair(BaseModel):
    """One word + its IPA transcription, as stored on the dictionary row."""

    word: str = Field(..., description="Zolai headword")
    ipa: str | None = Field(
        default=None, description="Stored IPA transcription (null when unset)"
    )
    source: str = Field(default="", description="Dictionary source identifier")


class IPAWordList(BaseModel):
    """Cursor-paginated list of word + IPA pairs."""

    items: list[IPAWordPair] = Field(
        default_factory=list, description="Word + IPA pairs on this page"
    )
    next_cursor: str | None = Field(
        default=None,
        description="Opaque cursor for the next page, or null on the last page",
    )


class IPAWordRequest(BaseModel):
    """Request body for setting / correcting a word's IPA."""

    ipa: str = Field(..., description="IPA transcription to store", min_length=1)


class IPAWordResponse(BaseModel):
    """Response after setting / correcting a word's IPA."""

    word: str = Field(..., description="Zolai headword")
    ipa: str = Field(..., description="Stored IPA transcription")
    source: str = Field(default="", description="Dictionary source identifier")


class IPAFromZolaiRequest(BaseModel):
    """Request body for auto-generating IPA from Zolai orthography."""

    text: str = Field(
        ...,
        description="Zolai/Tedim orthography string",
        min_length=1,
    )
    include_tones: bool = Field(
        default=False,
        description="Whether to include IPA tone marks for tone digits",
    )


class IPAFromZolaiResponse(BaseModel):
    """Response from auto-generating IPA."""

    word: str = Field(..., description="Original Zolai input")
    ipa: str = Field(..., description="Generated IPA transcription")
    unmapped: list[str] = Field(
        default_factory=list,
        description="Zolai segments that could not be mapped to IPA",
    )


# ---------------------------------------------------------------------------
# Endpoints (conversion — existing, unchanged)
# ---------------------------------------------------------------------------


@router.get("/health")
async def ipa_health() -> dict[str, str]:
    """Health check for the IPA bridge service."""
    return {"status": "ok", "service": "ipa-bridge", "version": "0.1.0"}


@router.post("/to-zolai", response_model=IPAToZolaiResponse)
async def convert_ipa_to_zolai(req: IPAToZolaiRequest) -> IPAToZolaiResponse:
    """Convert IPA transcription to Zolai/Tedim orthography."""
    zolai = ipa_to_zolai(req.ipa, apply_tones=req.apply_tones)

    # Detect unmapped segments (bracketed in output)
    import re

    unmapped = re.findall(r"\[([^\]]+)\]", zolai)
    # Remove bracket markers from output
    clean_zolai = re.sub(r"\[([^\]]+)\]", r"\1", zolai)

    return IPAToZolaiResponse(
        zolai=clean_zolai,
        input=req.ipa,
        unmapped=unmapped,
    )


@router.post("/to-ipa", response_model=ZolaiToIPAResponse)
async def convert_zolai_to_ipa(req: ZolaiToIPARequest) -> ZolaiToIPAResponse:
    """Convert Zolai/Tedim orthography to IPA transcription."""
    ipa = zolai_to_ipa(req.text, include_tones=req.include_tones)

    # Detect unmapped segments (anything not a standard Zolai char or tone digit)

    zolai_chars = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ12345 '’-")
    unmapped = sorted(set(c for c in req.text if c not in zolai_chars))

    return ZolaiToIPAResponse(
        ipa=ipa,
        input=req.text,
        unmapped=unmapped,
    )


@router.post("/round-trip", response_model=RoundTripResponse)
async def round_trip(req: RoundTripRequest) -> RoundTripResponse:
    """Perform IPA → Zolai → IPA round-trip stability check."""
    zolai, back, is_stable = round_trip_ipa_zolai(req.ipa)

    return RoundTripResponse(
        ipa=req.ipa,
        zolai=zolai,
        round_tripped_ipa=back,
        is_stable=is_stable,
    )


@router.get("/maps/consonants")
async def get_consonant_map() -> dict[str, str]:
    """Return the IPA→Zolai consonant mapping table."""
    return IPA_ZOLAI_MAP


@router.get("/maps/vowels")
async def get_vowel_map() -> dict[str, str]:
    """Return the IPA→Zolai vowel mapping table."""
    return {k: v for k, v in IPA_ZOLAI_MAP.items() if len(k) == 1 and k in "aeiouəɛɔɐ"}


@router.get("/maps/tones")
async def get_tone_map() -> dict[str, str]:
    """Return the IPA tone → Zolai tone number mapping table."""
    return IPA_TO_ZOLAI_TONES


# ---------------------------------------------------------------------------
# Endpoints (per-word IPA storage — new)
# ---------------------------------------------------------------------------


def _word_row_to_pair(row: dict[str, Any]) -> IPAWordPair:
    """Build an IPAWordPair from a dictionary row dict."""
    return IPAWordPair(
        word=row.get("zolai", ""),
        ipa=row.get("ipa"),
        source=row.get("source", ""),
    )


@router.get("/words", response_model=IPAWordList)
async def list_ipa_words(
    q: str | None = Query(
        default=None,
        description="Optional substring filter on headword or IPA",
    ),
    limit: int = Query(default=50, ge=1, le=200, description="Page size (capped at 200)"),
    cursor: str | None = Query(
        default=None,
        description="Opaque ``<id>:dictionary`` cursor copied from the previous page's next_cursor",
    ),
) -> IPAWordList:
    """List word + IPA pairs from the dictionary table.

    Returns rows that have an IPA transcription stored, optionally filtered by a
    substring match on headword or IPA. Cursor-paginated using the row id.
    """
    from sqlalchemy import MetaData, Table, or_, select

    db = get_manager()
    metadata = MetaData()
    table = Table("dictionary", metadata, autoload_with=db.engine)

    with db.engine.connect() as conn:
        stmt = select(table).where(table.c.ipa.is_not(None))
        if q:
            pattern = f"%{q}%"
            stmt = stmt.where(
                or_(
                    table.c.zolai.ilike(pattern),
                    table.c.ipa.ilike(pattern),
                )
            )
        # Cursor pagination: rows after the given id
        if cursor:
            try:
                cursor_id = int(cursor.split(":")[0])
            except (ValueError, IndexError):
                raise HTTPException(
                    status_code=400,
                    detail={"error": "invalid_cursor"},
                )
            stmt = stmt.where(table.c.id > cursor_id)
        stmt = stmt.order_by(table.c.id.asc()).limit(limit + 1)
        rows = conn.execute(stmt).fetchall()

    row_dicts = [dict(row._mapping) for row in rows]
    has_more = len(row_dicts) > limit
    items_data = row_dicts[:limit]
    items = [_word_row_to_pair(r) for r in items_data]
    next_cursor = f"{items_data[-1]['id']}:dictionary" if has_more and items_data else None

    return IPAWordList(items=items, next_cursor=next_cursor)


@router.get("/word/{word}", response_model=IPAWordResponse)
async def get_ipa_word(word: str) -> IPAWordResponse:
    """Get the stored IPA transcription for a single headword."""
    db = get_manager()
    rows = db.lookup_word(word)
    for row in rows:
        if row.get("zolai", "").lower() == word.lower():
            return IPAWordResponse(
                word=row.get("zolai", word),
                ipa=row.get("ipa") or "",
                source=row.get("source", ""),
            )
    # No exact match; fall back to first match
    if rows:
        row = rows[0]
        return IPAWordResponse(
            word=row.get("zolai", word),
            ipa=row.get("ipa") or "",
            source=row.get("source", ""),
        )
    raise HTTPException(status_code=404, detail={"error": "word_not_found"})


@router.put("/word/{word}", response_model=IPAWordResponse)
async def put_ipa_word(
    word: str,
    req: IPAWordRequest,
    _key: dict = Depends(require_scope("dataset:edit")),
) -> IPAWordResponse:
    """Set or correct the IPA transcription for a headword.

    Requires ``dataset:edit`` scope. Creates the dictionary row if absent.
    """

    db = get_manager()
    ok = db.enrich_word(word, ipa=req.ipa)
    if not ok:
        # Row does not exist yet: create it first, then set IPA.
        db.add_word(zolai=word, english="")
        db.enrich_word(word, ipa=req.ipa)
        # Re-read to confirm
        rows = db.lookup_word(word)
        if rows:
            row = rows[0]
            return IPAWordResponse(
                word=row.get("zolai", word),
                ipa=row.get("ipa") or req.ipa,
                source=row.get("source", ""),
            )
        raise HTTPException(status_code=500, detail={"error": "ipa_store_failed"})

    return IPAWordResponse(
        word=word,
        ipa=req.ipa,
        source="",
    )


@router.post("/word/{word}/from-zolai", response_model=IPAFromZolaiResponse)
async def ipa_from_zolai(word: str, req: IPAFromZolaiRequest) -> IPAFromZolaiResponse:
    """Auto-generate IPA from Zolai orthography using the IPA bridge.

    Does not persist — returns the generated IPA for the caller to review and
    optionally store via PUT /ipa/word/{word}.
    """
    ipa = zolai_to_ipa(req.text, include_tones=req.include_tones)

    # Detect unmapped segments
    zolai_chars = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ12345 '’-")
    unmapped = sorted(set(c for c in req.text if c not in zolai_chars))

    return IPAFromZolaiResponse(
        word=req.text,
        ipa=ipa,
        unmapped=unmapped,
    )
