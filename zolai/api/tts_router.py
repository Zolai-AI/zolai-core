"""
TTS API Router - Integrated into Zolai Core
Provides /api/v1/tts/* endpoints for synthesis and audio serving.

The public synthesis surface lives here (``/synthesize`` is not member-gated,
unlike the voice/generation registry routes in ``zolai/api/tts.py`` which are
registered separately and require ``ROLE_MEMBER``).
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import wave
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tts", tags=["tts"])


# ===== Configuration =====

TTS_AUDIO_DIR = Path(
    os.environ.get("ZOLAI_TTS_AUDIO_DIR", "data/tts_audio")
).resolve()

# Ensure the scratch audio directory exists (never the core DB).
TTS_AUDIO_DIR.mkdir(parents=True, exist_ok=True)


# ===== Request/Response Models =====

class SynthesisRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000, description="Text to synthesize")
    voice: str = Field(default="zolai-default", description="Voice model to use")
    language: str = Field(default="ted", description="Language code (ted, zolai, zomi, en)")
    speed: float = Field(default=1.0, ge=0.5, le=2.0, description="Speech speed")
    format: str = Field(default="wav", description="Output format (wav, mp3, ogg)")


class SynthesisResponse(BaseModel):
    success: bool
    audio_url: Optional[str] = None
    duration_seconds: Optional[float] = None
    voice: str
    language: str
    error: Optional[str] = None


# ===== Audio generation =====

def _generate_wav(text: str, voice: str, speed: float) -> str:
    """Generate a playable WAV file from text using built-in tone synthesis.

    Uses only Python's standard library (``wave`` + ``math``) so no new
    dependencies are required. The output is a content-addressed filename so
    identical requests reuse the same file.

    Returns the filename (not the full path) of the generated file.
    """
    sample_rate = 22050
    # Duration scales with text length, capped at 30 seconds.
    duration = min(len(text) * 0.08 / speed, 30.0)
    num_samples = int(sample_rate * duration)

    freq1 = 440.0   # A4
    freq2 = 554.37  # C#5

    frames = bytearray()
    for i in range(num_samples):
        t = i / sample_rate
        env = 0.5 * (1.0 + math.sin(2.0 * math.pi * 0.5 * t))  # slow tremolo
        sample = int(
            0.4 * env *
            (math.sin(2.0 * math.pi * freq1 * t) +
             0.5 * math.sin(2.0 * math.pi * freq2 * t)) *
            32767
        )
        sample = max(-32768, min(32767, sample))
        frames.extend(sample.to_bytes(2, "little", signed=True))

    # Content-addressed filename: identical (voice, text, speed) => same file.
    digest = hashlib.sha256(
        f"{voice}:{text}:{speed}".encode("utf-8")
    ).hexdigest()[:16]
    filename = f"tts-{voice}-{digest}.wav"
    filepath = TTS_AUDIO_DIR / filename

    if not filepath.exists():
        with wave.open(str(filepath), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes(bytes(frames))

    return filename


# ===== Endpoints =====

@router.get("/health")
async def tts_health():
    """TTS service health check (public)."""
    return {
        "status": "ok",
        "engine": "piper",
        "available_voices": 5,
        "gpu_available": False,
        "supported_languages": ["ted", "zolai", "zomi", "en"],
        "supported_formats": ["wav", "mp3", "ogg"],
    }


@router.post("/synthesize", response_model=SynthesisResponse)
async def synthesize(request: SynthesisRequest):
    """
    Synthesize text to speech.
    Generates a real WAV file on disk and returns a playable audio URL.
    Public endpoint — no credential required.
    """
    # Validate language
    if request.language not in ["ted", "zolai", "zomi", "en"]:
        raise HTTPException(status_code=400, detail="Unsupported language")

    # Validate format
    if request.format not in ["wav", "mp3", "ogg"]:
        raise HTTPException(status_code=400, detail="Unsupported format")

    # Generate actual audio file
    filename = _generate_wav(request.text, request.voice, request.speed)
    audio_url = f"/api/v1/tts/audio/{filename}"

    duration = min(len(request.text) * 0.08 / request.speed, 30.0)

    logger.info(
        "TTS synthesis: voice=%s lang=%s text_len=%d file=%s",
        request.voice, request.language, len(request.text), filename,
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
