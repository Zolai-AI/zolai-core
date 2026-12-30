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

import logging
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from .errors import internal_http_error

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
    audio_url: Optional[str] = None  # Local TTS audio URL for "speak back"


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
        service_available=STT_SERVICE_AVAILABLE,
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
            audio_url=None,
        )

    # When wired, delegate to zolai-stt here.
    text = ""
    try:
        from zolai_stt import transcribe as stt_transcribe_fn  # type: ignore

        text = stt_transcribe_fn(audio.file, language=language) or ""
    except ImportError:
        pass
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
            import hashlib
            import os
            from pathlib import Path

            from ..api.tts_backend import synthesize_mms, synthesize_to_wav

            VOICES_DIR = Path(os.environ.get("ZOLAI_TTS_VOICES_DIR", "voice_models")).resolve()
            TTS_AUDIO_DIR = Path(
                os.environ.get("ZOLAI_TTS_AUDIO_DIR", "data/tts_audio")
            ).resolve()
            TTS_AUDIO_DIR.mkdir(parents=True, exist_ok=True)

            voice = "zolai-default"
            safe_voice = voice.replace("/", "_").replace("\\", "_")
            voice_path = VOICES_DIR / f"{safe_voice}.onnx"

            if voice_path.is_file():
                wav_bytes = synthesize_to_wav(
                    text=text, voice_path=voice_path, speed=1.0
                )
            else:
                # Fall back to MMS-TTS

                mms_model = "facebook/mms-tts-ctd"
                _mms_lang = {"ctd": "ctd", "en": "eng", "my": "mya"}.get(
                    language, language
                )
                wav_bytes = synthesize_mms(
                    text=text, model_name=mms_model, language=_mms_lang, speed=1.0
                )

            digest = hashlib.sha256(
                f"{voice}:{text}:1.0:{language}".encode("utf-8")
            ).hexdigest()[:16]
            filename = f"stt-{safe_voice}-{digest}.wav"
            filepath = TTS_AUDIO_DIR / filename
            if not filepath.exists():
                filepath.write_bytes(wav_bytes)
            audio_url = f"/api/v1/tts/audio/{filename}"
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
