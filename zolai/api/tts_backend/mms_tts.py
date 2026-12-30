"""
Meta MMS-TTS synthesis engine for zolai-core.

Uses transformers VitsModel + AutoProcessor to run MMS-TTS
models (facebook/mms-tts-*) locally via PyTorch CPU.

Models: facebook/mms-tts-ctd (Tedim/Zolai), facebook/mms-tts-eng (English),
facebook/mms-tts-mya (Myanmar/Burmese), plus 1100+ other MMS TTS models.
"""

from __future__ import annotations

import io
import threading
import wave

import numpy as np
import torch
from transformers import AutoProcessor
from transformers.models.vits.modeling_vits import VitsModel


CONFIGURED_MMS_MODELS = frozenset(
    {
        "facebook/mms-tts-ctd",
        "facebook/mms-tts-eng",
        "facebook/mms-tts-mya",
    }
)


class MMSVoice:
    """An MMS-TTS model loaded via HuggingFace Transformers."""

    def __init__(self, model_name: str):
        self.model_name = model_name
        self.processor = None
        self.model = None
        self.sample_rate = 16000  # MMS-TTS default sample rate
        self._loaded = False
        self._load_lock = threading.Lock()
        self._synthesis_lock = threading.Lock()

    def _load(self):
        """Lazy-load the MMS model and processor."""
        if self._loaded:
            return
        with self._load_lock:
            if self._loaded:
                return
            self.processor = AutoProcessor.from_pretrained(self.model_name)
            self.model = VitsModel.from_pretrained(self.model_name)
            self.model.eval()
            self._loaded = True

    def synthesize(
        self,
        text: str,
        language: str = "ctd",
        speed: float = 1.0,
    ) -> bytes:
        """Synthesize text to WAV bytes using MMS-TTS.

        Args:
            text: Text to synthesize.
            language: Language code (ctd, eng, mya, etc.).
            speed: Speech rate multiplier (0.5-2.0).

        Returns:
            WAV audio as bytes.
        """
        with self._synthesis_lock:
            self._load()

            # Process text through MMS processor
            inputs = self.processor(text=text, return_tensors="pt", language=language)

            # Generate speech
            with torch.no_grad():
                output = self.model(**inputs)

        # Extract audio waveform
        audio = output.waveform.squeeze().cpu().numpy()

        # Apply speed adjustment by resampling if needed
        if speed != 1.0:

            new_length = int(len(audio) / speed)
            audio = np.interp(
                np.linspace(0, len(audio) - 1, new_length),
                np.arange(len(audio)),
                audio,
            )

        # Convert float32 [-1, 1] to int16 PCM
        audio_int16 = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)

        # Write WAV bytes
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.sample_rate)
            wav.writeframes(audio_int16.tobytes())

        return buf.getvalue()


_VOICE_CACHE: dict[str, MMSVoice] = {}
_VOICE_CACHE_LOCK = threading.Lock()


def discover_mvoices() -> list[dict]:
    """Return list of available MMS-TTS voice models."""
    voices = [
        {
            "id": "facebook/mms-tts-ctd",
            "name": "MMS-TTS Tedim/Zolai (ctd)",
            "path": "facebook/mms-tts-ctd",
            "language": "ctd",
            "speaker_id": "0",
        },
        {
            "id": "facebook/mms-tts-eng",
            "name": "MMS-TTS English (eng)",
            "path": "facebook/mms-tts-eng",
            "language": "en",
            "speaker_id": "0",
        },
        {
            "id": "facebook/mms-tts-mya",
            "name": "MMS-TTS Burmese (mya)",
            "path": "facebook/mms-tts-mya",
            "language": "mya",
            "speaker_id": "0",
        },
    ]
    return voices


def synthesize_mms(
    text: str,
    model_name: str = "facebook/mms-tts-ctd",
    language: str = "ctd",
    speed: float = 1.0,
) -> bytes:
    """Synthesize with lazy process-local reuse for the three configured models.

    The cache is intentionally bounded to ``CONFIGURED_MMS_MODELS``. A custom
    model id remains supported for API compatibility, but is not retained.
    """
    if model_name in CONFIGURED_MMS_MODELS:
        with _VOICE_CACHE_LOCK:
            voice = _VOICE_CACHE.get(model_name)
            if voice is None:
                voice = MMSVoice(model_name)
                _VOICE_CACHE[model_name] = voice
    else:
        voice = MMSVoice(model_name)
    return voice.synthesize(text=text, language=language, speed=speed)
