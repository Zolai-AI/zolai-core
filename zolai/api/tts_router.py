"""
TTS API Router - Integrated into Zolai Core.

Provides /api/v1/tts/* endpoints for real speech synthesis via:
1. Piper ONNX voices (local .onnx files in voice_models/)
2. MMS-TTS (facebook/mms-tts-* models via transformers/onnxruntime)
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
    discover_mvoices,
    discover_voices,
    synthesize_mms,
    synthesize_to_wav,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tts", tags=["tts"])


VOICES_DIR = Path(os.environ.get("ZOLAI_TTS_VOICES_DIR", "voice_models")).resolve()
TTS_AUDIO_DIR = Path(os.environ.get("ZOLAI_TTS_AUDIO_DIR", "data/tts_audio")).resolve()
VOICES_DIR.mkdir(parents=True, exist_ok=True)
TTS_AUDIO_DIR.mkdir(parents=True, exist_ok=True)

#: MMS-TTS model per API language code. Used when a client sends a friendly
#: voice name (e.g. the studio/word-speaker default "zolai-default") instead of
#: a full HuggingFace model id, so synthesis always picks a real model.
MMS_MODEL_BY_LANGUAGE: dict[str, str] = {
    "ctd": "facebook/mms-tts-ctd",
    "en": "facebook/mms-tts-eng",
    "my": "facebook/mms-tts-mya",
}


class SynthesisRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000)
    voice: str = Field(default="zolai-default")
    language: str = Field(default="ctd")
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    format: str = Field(default="wav")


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


@router.get("/health")
async def tts_health():
    try:
        voice_count = len(discover_voices(VOICES_DIR)) + len(discover_mvoices())
    except Exception:
        voice_count = 0
    return {
        "status": "ok",
        "engine": "piper-onnx + mms-tts",
        "available_voices": voice_count,
        "gpu_available": False,
        "supported_languages": ["ctd", "en", "my"],
        "supported_formats": ["wav"],
    }


@router.post("/synthesize", response_model=SynthesisResponse)
async def synthesize(request: SynthesisRequest):
    if request.language not in ["ctd", "en", "my"]:
        raise HTTPException(status_code=400, detail="Unsupported language")
    if request.format not in ["wav"]:
        raise HTTPException(status_code=400, detail="Only WAV format is supported")

    # Sanitize voice name for filesystem
    safe_voice = request.voice.replace("/", "_").replace("\\", "_")
    voice_path = VOICES_DIR / f"{safe_voice}.onnx"

    # Try Piper ONNX first
    if voice_path.is_file():
        try:
            wav_bytes = synthesize_to_wav(text=request.text, voice_path=voice_path, speed=request.speed)
        except Exception as exc:
            logger.exception("TTS synthesis failed for voice=%s", request.voice)
            raise HTTPException(status_code=500, detail=f"Synthesis failed: {exc}")
    else:
        # Fall back to MMS-TTS. Accept a full HuggingFace model id
        # ("facebook/mms-tts-*"), or a friendly voice name such as the
        # studio/word-speaker default "zolai-default", which resolves to the
        # MMS model for the requested language so synthesis always works.
        if "mms-tts-" in request.voice:
            mms_model = request.voice
        else:
            mms_model = MMS_MODEL_BY_LANGUAGE.get(
                request.language, f"facebook/mms-tts-{request.language}"
            )
        # MMS-TTS processor expects ISO 639-3 codes (ctd, eng, mya), not API codes (ctd, en, my).
        _mms_lang = {"ctd": "ctd", "en": "eng", "my": "mya"}.get(request.language, request.language)
        try:
            wav_bytes = synthesize_mms(
                text=request.text,
                model_name=mms_model,
                language=_mms_lang,
                speed=request.speed,
            )
        except Exception as exc:
            logger.exception("TTS synthesis failed for model=%s", mms_model)
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Synthesis failed: {exc}. Voice '{request.voice}' "
                    f"(model '{mms_model}') could not be synthesized."
                ),
            )

    # Content-addressed filename
    digest = hashlib.sha256(
        f"{request.voice}:{request.text}:{request.speed}:{request.language}".encode("utf-8")
    ).hexdigest()[:16]
    filename = f"tts-{safe_voice}-{digest}.wav"
    filepath = TTS_AUDIO_DIR / filename

    if not filepath.exists():
        filepath.write_bytes(wav_bytes)

    audio_url = f"/api/v1/tts/audio/{filename}"

    try:
        import wave as _wave
        with _wave.open(str(filepath), "rb") as _w:
            n_frames = _w.getnframes()
            rate = _w.getframerate()
            duration = n_frames / rate if rate else None
    except Exception:
        duration = None

    return SynthesisResponse(
        success=True,
        audio_url=audio_url,
        duration_seconds=duration,
        voice=request.voice,
        language=request.language,
    )


@router.get("/audio/{filename}")
async def get_audio(filename: str):
    safe_name = os.path.basename(filename)
    filepath = TTS_AUDIO_DIR / safe_name
    if not filepath.exists():
        raise HTTPException(status_code=404, detail="Audio file not found")
    return FileResponse(
        path=str(filepath),
        media_type="audio/wav",
        filename=safe_name,
        content_disposition_type="inline",
    )


@router.get("/voices/local", response_model=VoicesListResponse)
async def list_local_voices():
    voices = discover_voices(VOICES_DIR) + discover_mvoices()
    return VoicesListResponse(voices=[VoiceInfo(**v) for v in voices], total=len(voices))


@router.get("/voices/local/{voice_id}", response_model=VoiceInfo)
async def get_local_voice(voice_id: str):
    voices = discover_voices(VOICES_DIR) + discover_mvoices()
    for v in voices:
        if v.id == voice_id:
            return v
    raise HTTPException(status_code=404, detail=f"Voice '{voice_id}' not found")


# --- Explorer-compatible aliases (no /local segment) -----------------------

def _voice_to_explorer(v: dict, provider: str) -> dict:
    return {
        "voice_key": v.get("id", ""),
        "provider": provider,
        "provider_voice_id": v.get("name", ""),
        "style_default": None,
        "is_active": True,
        "legal_status": "unknown",
        "legal_notes": None,
        "publishable": True,
    }


@router.get("/voices")
async def list_voices_explorer():
    """Alias for /voices/local — matches the explorer's expected path.

    Returns voices in the schema the explorer frontend expects:
    { count, voices: [{ voice_key, provider, provider_voice_id, ... }] }
    """
    piper = discover_voices(VOICES_DIR)
    mms = discover_mvoices()
    voices = [_voice_to_explorer(v, "piper") for v in piper]
    voices += [_voice_to_explorer(v, "mms") for v in mms]
    return {"count": len(voices), "voices": voices}


@router.get("/voices/{voice_key}")
async def get_voice_explorer(voice_key: str):
    """Alias for /voices/local/{voice_id} — matches the explorer's expected path."""
    piper = discover_voices(VOICES_DIR)
    mms = discover_mvoices()
    for v in piper:
        if v.get("id") == voice_key:
            return _voice_to_explorer(v, "piper")
    for v in mms:
        if v.get("id") == voice_key:
            return _voice_to_explorer(v, "mms")
    raise HTTPException(status_code=404, detail=f"Voice '{voice_key}' not found")


@router.get("/generations")
async def list_tts_generations_api_v1():
    """Empty generations list — no generations table exists yet.

    Matches the explorer's expected schema: { count, generations: [] }.
    """
    return {"count": 0, "generations": []}
