"""TTS integration surface for Zolai Core.

Stable interfaces consumed by the ``zolai-tts`` pipeline:

- :func:`normalize_text` / :func:`normalize` — ZVS-aware, deterministic
  normalization for TTS input.
- :func:`g2p` / :func:`graphemes` — rule-based grapheme segmentation
  using the canonical ZVS 2018 syllable inventory.
- :func:`phonemize` — best-effort phonemization with graceful fallback.
- :data:`DIGRAPHS` / :data:`VOWELS` / :data:`TONE_DIACRITICS` —
  canonical orthographic inventories.

The voice/generation registry lives in ``zolai.api.tts`` (HTTP) and the
``tts_voices`` / ``tts_generations`` DB tables.
"""

from .frontend import (
    DIGRAPHS,
    TONE_DIACRITICS,
    VOWELS,
    frontend_capabilities,
    g2p,
    graphemes,
    normalize,
    normalize_text,
    phonemize,
    syllabify,
)

__all__ = [
    "DIGRAPHS",
    "TONE_DIACRITICS",
    "VOWELS",
    "frontend_capabilities",
    "g2p",
    "graphemes",
    "normalize",
    "normalize_text",
    "phonemize",
    "syllabify",
]
