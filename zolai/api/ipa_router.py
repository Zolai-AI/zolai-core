"""
IPA↔Zolai/Tedim (CTD) bridge API.

Provides endpoints for converting between International Phonetic Alphabet (IPA)
transcription and Zolai/Tedim orthography. All endpoints are read-only and do
not require authentication.

Routes:
    GET  /api/v1/ipa/health     — service health check
    POST /api/v1/ipa/to-zolai   — IPA → Zolai orthography
    POST /api/v1/ipa/to-ipa     — Zolai orthography → IPA
    POST /api/v1/ipa/round-trip — IPA → Zolai → IPA round-trip stability check
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from zolai.ipa.bridge import (
    IPA_ZOLAI_MAP,
    ZOLAI_IPA_MAP,
    ipa_to_zolai,
    zolai_to_ipa,
    round_trip_ipa_zolai,
)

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
# Endpoints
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
    import re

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
