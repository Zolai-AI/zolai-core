"""
TTS API Router - Integrated into Zolai Core.

Provides /api/v1/tts/* endpoints for real Piper ONNX voice synthesis and audio
serving. The public synthesis surface lives here (``/synthesize`` is not
member-gated, unlike the voice/generation registry routes in
``zolai/api/tts.py`` which are registered separately and require ``ROLE_MEMBER``).

Real synthesis uses Piper VITS ONNX models via onnxruntime. Voice files live in
``$ZOLAI_TTS_VOICES_DIR`` (default ``voice_models/``). A voice is a pair of
``<name>.onnx`` + ``<name>.onnx.json`` sidecar config.
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from zolai.api.tts_backend import (
    PiperOnnxVoice,
    discover_voices,
    synthesize_to_wav,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tts", tags=["tts"])


# ===== Configuration =====

VOICES_DIR = Path(
    os.environ.get("ZOLAI_TTS_VOICES_DIR", "voice_models")
).resolve()
TTS_AUDIO_DIR = Path(
    os.environ.get("ZOLAI_TTS_AUDIO_DIR", "data/tts_audio")
).resolve()

# Ensure directories exist (never the core DB).
VOICES_DIR.mkdir(parents=True, exist_ok=True)
TTS_AUDIO_DIR.mkdir(parents=True, exist_ok=True)


# ===== Request/Response Models =====

class SynthesisRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000, description="Text to synthesize")
    voice: str = Field(default="zolai-default", description="Voice model ID (see /api/v1/voices/local)")
    language: str = Field(default="ctd", description="Language code (ctd, en)")
    speed: float = Field(default=1.0, ge=0.5, le=2.0, description="Speech speed multiplier")
    format: str = Field(default="wav", description="Output format (wav)")


class SynthesisResponse(BaseModel):
    success: bool
    audio_url: Optional[str] = None
    duration_seconds: Optional[float] = None
    voice: str
    language: str
    error: Optional[str] = None


class VoiceInfo(BaseModel):
    id: str
    name: str
    path: str
    language: str
    speaker_id: str


class VoicesListResponse(BaseModel):
    voices: list[VoiceInfo]
    total: int


# ===== Voice discovery =====

def list_available_voices() -> list[VoiceInfo]:
    """List all available Piper voice models in VOICES_DIR."""
    voice_dicts = discover_voices(VOICES_DIR)
    return [VoiceInfo(**v) for v in voice_dicts]


# ===== Endpoints =====

@router.get("/health")
async def tts_health():
    """TTS service health check (public)."""
    try:
        voice_count = len(list_available_voices())
    except Exception:
        voice_count = 0

    return {
        "status": "ok",
        "engine": "piper-onnx",
        "available_voices": voice_count,
        "gpu_available": False,
        "supported_languages": ["ctd", "en"],
        "supported_formats": ["wav"],
    }


@router.post("/synthesize", response_model=SynthesisResponse)
async def synthesize(request: SynthesisRequest):
    """
    Synthesize text to speech using a real Piper ONNX voice model.

    Public endpoint — no credential required. Generates a WAV file on disk
    and returns a playable audio URL.
    """
    # Validate language
    if request.language not in ["ctd", "en"]:
        raise HTTPException(status_code=400, detail="Unsupported language")

    # Validate format
    if request.format not in ["wav"]:
        raise HTTPException(status_code=400, detail="Only WAV format is supported")

    # Resolve voice path
    voice_path = VOICES_DIR / f"{request.voice}.onnx"
    if not voice_path.is_file():
        # Try exact path as given (could be an absolute path)
        alt = Path(request.voice)
        if alt.is_file():
            voice_path = alt
        else:
            # List available voices for helpful error
            available = [v.id for v in list_available_voices()]
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Voice '{request.voice}' not found. "
                    f"Available voices: {available}. "
                    f"Place a .onnx model at {VOICES_DIR / request.voice}.onnx "
                    f"with a .onnx.json sidecar."
                ),
            )

    # Generate audio file with content-addressed filename
    digest = hashlib.sha256(
        f"{request.voice}:{request.text}:{request.speed}:{request.language}".encode("utf-8")
    ).hexdigest()[:16]
    filename = f"tts-{request.voice}-{digest}.wav"
    filepath = TTS_AUDIO_DIR / filename

    if not filepath.exists():
        try:
            wav_bytes = synthesize_to_wav(
                text=request.text,
                voice_path=voice_path,
                speed=request.speed,
            )
            filepath.write_bytes(wav_bytes)
        except Exception as exc:
            logger.exception("TTS synthesis failed for voice=%s", request.voice)
            raise HTTPException(
                status_code=500,
                detail=f"Synthesis failed: {exc}",
            )

    audio_url = f"/api/v1/tts/audio/{filename}"

    # Estimate duration
    try:
        import wave as _wave
        with _wave.open(str(filepath), "rb") as _w:
            _frames = _w.getnframes()
            _rate = _w.getframerate()
            duration = _frames / _rate if _rate else None
    except Exception:
        duration = None

    logger.info(
        "TTS synthesis: voice=%s lang=%s text_len=%d voice_path=%s file=%s",
        request.voice, request.language, len(request.text), voice_path, filename,
    )

    return SynthesisResponse(
        success=True,
        audio_url=audio_url,
        duration_seconds=duration,
        voice=request.voice,
        language=request.language,
    )


@router.get("/audio/{filename}")
async def get_audio(filename: str):
    """Serve generated audio file from disk."""
    # Prevent path traversal — only the basename is served.
    safe_name = os.path.basename(filename)
    filepath = TTS_AUDIO_DIR / safe_name

    if not filepath.exists():
        raise HTTPException(status_code=404, detail="Audio file not found")

    return FileResponse(
        path=str(filepath),
        media_type="audio/wav",
        filename=safe_name,
    )


@router.get("/voices/local", response_model=VoicesListResponse)
async def list_local_voices():
    """List all available Piper voice models."""
    voices = list_available_voices()
    return VoicesListResponse(
        voices=voices,
        total=len(voices),
    )


@router.get("/voices/local/{voice_id}", response_model=VoiceInfo)
async def get_local_voice(voice_id: str):
    """Get details for a specific local voice."""
    voices = list_available_voices()
    for v in voices:
        if v.id == voice_id:
            return v
    raise HTTPException(status_code=404, detail=f"Voice '{voice_id}' not found")
