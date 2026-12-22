"""
STT (Speech-to-Text) API Router — integrated into Zolai Core.

Provides /api/v1/stt/* endpoints for speech transcription.

Routes:
    GET  /api/v1/stt/languages  — supported transcription languages
    POST /api/v1/stt/transcribe — transcribe audio to Zolai text

STT delegates to the zolai-stt service when available; otherwise returns a
graceful response so the explorer frontend can render an honest state.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/stt", tags=["stt"])

#: Languages STT can transcribe — aligned with TTS supported languages.
SUPPORTED_LANGUAGES = ["ctd", "en", "my"]

#: Whether an external STT service is reachable. Set to True when zolai-stt
#: is wired up; False means transcribe returns a graceful not-available reply.
STT_SERVICE_AVAILABLE = False


class Language(BaseModel):
    code: str
    name: str


class LanguagesResponse(BaseModel):
    languages: list[Language]
    total: int
    service_available: bool


class TranscribeResponse(BaseModel):
    text: str
    language: str
    confidence: Optional[float] = None
    service_available: bool
    note: Optional[str] = None


# ── Routes ─────────────────────────────────────────────────────────────────

@router.get("/languages", response_model=LanguagesResponse)
async def stt_languages():
    """Supported STT languages."""
    return LanguagesResponse(
        languages=[
            Language(code="ctd", name="Tedim Zolai (ZVS 2018)"),
            Language(code="en", name="English"),
            Language(code="my", name="Myanmar"),
        ],
        total=len(SUPPORTED_LANGUAGES),
        service_available=STT_SERVICE_AVAILABLE,
    )


@router.post("/transcribe", response_model=TranscribeResponse)
async def stt_transcribe(
    audio: UploadFile = File(..., description="Audio file to transcribe"),
    language: str = Form(default="ctd"),
    model: Optional[str] = Form(default=None),
):
    """Transcribe audio to text.

    When an external STT service (zolai-stt) is wired, this delegates to it.
    Otherwise returns a graceful response indicating the service is not yet
    available, so the explorer can render an honest state rather than failing.
    """
    if language not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported language '{language}'. Supported: {SUPPORTED_LANGUAGES}",
        )

    if not STT_SERVICE_AVAILABLE:
        # Read the audio just to validate it was sent, but don't transcribe.
        _ = await audio.read()
        return TranscribeResponse(
            text="",
            language=language,
            confidence=None,
            service_available=False,
            note=(
                "STT service not yet wired. Deploy zolai-stt and set "
                "STT_SERVICE_AVAILABLE=True to enable transcription."
            ),
        )

    # When wired, delegate to zolai-stt here.
    raise HTTPException(
        status_code=501, detail="STT transcription not implemented"
    )
