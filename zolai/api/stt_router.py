"""
STT (Speech-to-Text) API Router — integrated into Zolai Core.

Provides /api/v1/stt/* endpoints for speech transcription.

Routes:
    GET  /api/v1/stt/languages  — supported transcription languages
    POST /api/v1/stt/transcribe — transcribe audio to Zolai text, with local TTS audio output

STT delegates to the zolai-stt service when available; otherwise returns a
graceful response so the explorer frontend can render an honest state.
When transcription produces text, local TTS synthesis is attempted so the
result can be spoken back ("local speak").
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import tempfile
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .errors import internal_http_error

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/stt", tags=["stt"])

#: Languages STT can transcribe — aligned with TTS supported languages.
SUPPORTED_LANGUAGES = ["ctd", "en", "my"]

STTBackend = Callable[..., Any]


def get_stt_backend() -> STTBackend | None:
    """Resolve the optional backend without installing or downloading anything.

    This function is also the injection seam for deployments and tests. Runtime
    readiness is the presence of a callable backend, rather than a configuration
    flag that can claim readiness while the package is missing.
    """
    try:
        from zolai_stt import transcribe  # type: ignore
    except ImportError:
        return None
    return transcribe if callable(transcribe) else None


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
    audio_url: Optional[str] = None  # Local TTS audio URL for "speak back"


def _valid_wav_bytes(data: bytes) -> bool:
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            return wav.getnframes() > 0 and wav.getframerate() > 0
    except (EOFError, wave.Error):
        return False


def _valid_wav_file(path: Path) -> bool:
    try:
        with wave.open(str(path), "rb") as wav:
            return wav.getnframes() > 0 and wav.getframerate() > 0
    except (OSError, EOFError, wave.Error):
        return False


def _synthesize_speak_back(text: str, language: str) -> Optional[str]:
    """Synthesize and persist speak-back audio outside the request event loop."""
    from ..api.tts_backend import synthesize_mms, synthesize_to_wav

    voices_dir = Path(os.environ.get("ZOLAI_TTS_VOICES_DIR", "voice_models")).resolve()
    tts_audio_dir = Path(os.environ.get("ZOLAI_TTS_AUDIO_DIR", "data/tts_audio")).resolve()
    tts_audio_dir.mkdir(parents=True, exist_ok=True)

    voice = "zolai-default"
    safe_voice = voice.replace("/", "_").replace("\\", "_")
    voice_path = voices_dir / f"{safe_voice}.onnx"

    if voice_path.is_file():
        wav_bytes = synthesize_to_wav(text=text, voice_path=voice_path, speed=1.0)
    else:
        mms_model = "facebook/mms-tts-ctd"
        mms_language = {"ctd": "ctd", "en": "eng", "my": "mya"}.get(language, language)
        wav_bytes = synthesize_mms(
            text=text,
            model_name=mms_model,
            language=mms_language,
            speed=1.0,
        )

    digest = hashlib.sha256(f"{voice}:{text}:1.0:{language}".encode()).hexdigest()[:16]
    filename = f"stt-{safe_voice}-{digest}.wav"
    filepath = tts_audio_dir / filename
    if not _valid_wav_file(filepath):
        if not _valid_wav_bytes(wav_bytes):
            raise ValueError("speak-back synthesis returned an invalid WAV")

        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=filepath.parent,
                prefix=f".{filepath.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary = Path(temporary_file.name)
                temporary_file.write(wav_bytes)
            os.replace(temporary, filepath)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return f"/api/v1/tts/audio/{filename}"


# ── Routes ─────────────────────────────────────────────────────────────────

@router.get("/languages", response_model=LanguagesResponse)
def stt_languages() -> LanguagesResponse:
    """Supported STT languages."""
    return LanguagesResponse(
        languages=[
            Language(code="ctd", name="Tedim Zolai (ZVS 2018)"),
            Language(code="en", name="English"),
            Language(code="my", name="Myanmar"),
        ],
        total=len(SUPPORTED_LANGUAGES),
        service_available=get_stt_backend() is not None,
    )


@router.post("/transcribe", response_model=TranscribeResponse)
async def stt_transcribe(
    audio: UploadFile = File(..., description="Audio file to transcribe"),
    language: str = Form(default="ctd"),
    model: Optional[str] = Form(default=None),
) -> TranscribeResponse:
    """Transcribe audio to text.

    When an external STT service (zolai-stt) is wired, this delegates to it.
    Otherwise returns a graceful response indicating the service is not yet
    available, so the explorer frontend can render an honest state rather than
    failing.

    When transcription produces text, local TTS synthesis is attempted so the
    result can be spoken back ("local speak") — an ``audio_url`` is returned
    when TTS succeeds.
    """
    if language not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported language '{language}'. Supported: {SUPPORTED_LANGUAGES}",
        )

    backend = get_stt_backend()
    if backend is None:
        # Read the audio just to validate it was sent, but don't transcribe.
        _ = await audio.read()
        return TranscribeResponse(
            text="",
            language=language,
            confidence=None,
            service_available=False,
            note="STT service is unavailable on this runtime.",
            audio_url=None,
        )

    # When wired, delegate to zolai-stt here.
    text = ""
    try:
        text = await run_in_threadpool(backend, audio.file, language=language) or ""
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=logger,
            status_code=500,
            operation="stt.transcribe",
            code="transcription_failed",
            message="Speech transcription failed. Retry in a few seconds.",
        ) from exc

    # Attempt local TTS "speak back" of the transcribed text.
    audio_url: Optional[str] = None
    if text.strip():
        try:
            audio_url = await run_in_threadpool(_synthesize_speak_back, text, language)
        except Exception:
            logger.exception("Local TTS speak-back failed")
            # Don't fail the whole request if TTS fails — still return the text.

    return TranscribeResponse(
        text=text,
        language=language,
        confidence=None,
        service_available=True,
        note=None,
        audio_url=audio_url,
    )
