"""
Piper ONNX TTS engine for zolai-core.

Runs Piper VITS ONNX voice models directly via onnxruntime, bypassing the
piper-tts package (which requires Python < 3.13). This provides real
speech synthesis on Python 3.14+.

Usage::

    from zolai.api.tts_backend import synthesize_to_wav
    wav_bytes = synthesize_to_wav("hello world", voice_path="voices/en_US-lessac.onnx")
"""

from __future__ import annotations

import io
import json
import logging
import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort

logger = logging.getLogger(__name__)


# Default phoneme→ID fallback for common English/Zolai sounds when a voice
# does not ship a phoneme_id_map sidecar. This is a best-effort mapping;
# voices that ship their own map take precedence.
DEFAULT_PHONEME_ID_MAP: dict[str, int] = {
    " ": 0,
    "a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": 6, "g": 7, "h": 8,
    "i": 9, "j": 10, "k": 11, "l": 12, "m": 13, "n": 14, "o": 15,
    "p": 16, "q": 17, "r": 18, "s": 19, "t": 20, "u": 21, "v": 22,
    "w": 23, "x": 24, "y": 25, "z": 26,
    "aa": 27, "ae": 28, "ah": 29, "ao": 30, "aw": 31, "ay": 32,
    "b": 33, "ch": 34, "d": 35, "dh": 36, "eh": 37, "er": 38, "ey": 39,
    "f": 40, "g": 41, "hh": 42, "ih": 43, "iy": 44, "jh": 45, "k": 46,
    "l": 47, "m": 48, "n": 49, "ng": 50, "ow": 51, "oy": 52, "p": 53,
    "r": 54, "s": 55, "sh": 56, "t": 57, "th": 58, "uh": 59, "uw": 60,
    "v": 61, "w": 62, "y": 63, "z": 64, "zh": 65,
}


class PiperOnnxVoice:
    """A Piper voice loaded from an .onnx model + .json sidecar config."""

    def __init__(self, model_path: str | Path):
        self.model_path = Path(model_path)
        if not self.model_path.is_file():
            raise FileNotFoundError(f"Piper voice model not found: {self.model_path}")

        # Load sidecar config (.json next to .onnx)
        self.config = self._load_config()
        self.phoneme_id_map: dict[str, int] = dict(
            self.config.get("phoneme_id_map", DEFAULT_PHONEME_ID_MAP)
        )
        self.sample_rate = int(
            self.config.get("audio", {}).get("sample_rate", 22050)
        )
        self.num_speakers = int(self.config.get("num_speakers", 1))

        # Load ONNX model
        self.session = ort.InferenceSession(str(self.model_path))
        self.input_names = [inp.name for inp in self.session.get_inputs()]
        self.output_names = [out.name for out in self.session.get_outputs()]

        logger.info(
            "Loaded Piper voice %s (sample_rate=%d, speakers=%d, inputs=%s)",
            self.model_path.name, self.sample_rate, self.num_speakers,
            self.input_names,
        )

    def _load_config(self) -> dict[str, Any]:
        """Load sidecar .json config next to the .onnx model."""
        config_path = Path(str(self.model_path) + ".json")
        if config_path.is_file():
            try:
                return json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning("Failed to load voice config %s: %s", config_path, exc)
        return {}

    def text_to_phoneme_ids(self, text: str) -> list[int]:
        """Convert text to phoneme IDs using the voice's phoneme_id_map.

        Falls back to character-by-character mapping when phonemes are not
        individually mapped. Unknown characters are skipped.
        """
        text = text.lower().strip()
        ids: list[int] = []
        i = 0
        while i < len(text):
            # Try longest match first (up to 3 chars for digraphs)
            matched = False
            for length in (3, 2, 1):
                segment = text[i : i + length]
                if segment in self.phoneme_id_map:
                    ids.append(self.phoneme_id_map[segment])
                    i += length
                    matched = True
                    break
            if not matched:
                ch = text[i]
                if ch in self.phoneme_id_map:
                    ids.append(self.phoneme_id_map[ch])
                # Skip unknown characters (spaces, punctuation, etc.)
                i += 1
        return ids

    def synthesize(
        self,
        text: str,
        speed: float = 1.0,
        noise_scale: float = 0.667,
        noise_scale_w: float = 0.8,
        speaker_id: int = 0,
    ) -> bytes:
        """Synthesize text to WAV audio bytes.

        Args:
            text: Text to synthesize.
            speed: Speech rate multiplier (1.0 = normal).
            noise_scale: Amount of randomness (0.0-1.0).
            noise_scale_w: Amount of randomness for duration.
            speaker_id: Speaker index for multi-speaker models.

        Returns:
            WAV audio as bytes.
        """
        phoneme_ids = self.text_to_phoneme_ids(text)
        if not phoneme_ids:
            raise ValueError("No phonemes generated from text")

        # Prepare ONNX inputs
        input_ids = np.array([phoneme_ids], dtype=np.int64)
        input_lengths = np.array([len(phoneme_ids)], dtype=np.int64)
        scales = np.array(
            [noise_scale, 1.0 / max(speed, 0.01), noise_scale_w], dtype=np.float32
        )
        sid = np.array([speaker_id], dtype=np.int64)

        # Build feed dict based on actual input names
        feed: dict[str, np.ndarray] = {}
        name_to_val = {
            "input": input_ids,
            "input_lengths": input_lengths,
            "scales": scales,
            "sid": sid,
        }
        for name in self.input_names:
            if name in name_to_val:
                feed[name] = name_to_val[name]
            else:
                logger.warning("Unknown model input: %s", name)

        # Run inference
        output = self.session.run(self.output_names, feed)
        audio = np.asarray(output[0], dtype=np.float32)

        # Squeeze to 1D: [1, 1, N] -> [N] or [1, N] -> [N]
        audio = np.squeeze(audio)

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


def discover_voices(voices_dir: str | Path = "voices") -> list[dict[str, str]]:
    """Scan a directory for Piper voice models (.onnx + .json sidecar).

    Returns a list of dicts with keys: id, name, path, language.
    """
    voices_dir = Path(voices_dir)
    if not voices_dir.is_dir():
        return []

    voices: list[dict[str, str]] = []
    for onnx_path in sorted(voices_dir.glob("*.onnx")):
        voice_id = onnx_path.stem
        config: dict[str, Any] = {}
        json_path = Path(str(onnx_path) + ".json")
        if json_path.is_file():
            try:
                config = json.loads(json_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass

        voices.append(
            {
                "id": voice_id,
                "name": config.get("name", voice_id),
                "path": str(onnx_path.resolve()),
                "language": config.get("language", "en"),
                "speaker_id": str(config.get("speaker_id", 0)),
            }
        )
    return voices


def synthesize_to_wav(
    text: str,
    voice_path: str | Path,
    speed: float = 1.0,
    noise_scale: float = 0.667,
    noise_scale_w: float = 0.8,
    speaker_id: int = 0,
) -> bytes:
    """Convenience function: synthesize text to WAV bytes using a Piper ONNX voice.

    Args:
        text: Text to synthesize.
        voice_path: Path to a Piper .onnx voice model.
        speed: Speech rate multiplier.
        noise_scale: Amount of randomness (0.0-1.0).
        noise_scale_w: Amount of duration randomness.
        speaker_id: Speaker index for multi-speaker models.

    Returns:
        WAV audio as bytes.
    """
    voice = PiperOnnxVoice(voice_path)
    return voice.synthesize(
        text=text,
        speed=speed,
        noise_scale=noise_scale,
        noise_scale_w=noise_scale_w,
        speaker_id=speaker_id,
    )
