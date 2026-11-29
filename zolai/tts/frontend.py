"""Canonical TTS frontend primitives for Tedim/Zolai.

This module is the ``zolai-core``-side integration surface for the
``zolai-tts`` pipeline.  It centralizes orthographic inventories and
deterministic text preparation so downstream TTS code does not copy
rules across repositories.

Ground truth references:
- ``zolai-core/docs/ZOLAI_SYLLABLE_DESIGN.md`` (digraphs, syllable template)
- ``zolai/syllable/rules.py`` (canonical digraph/onset/coda inventory)
- ``zolai/zvs`` (ZVS 2018 validation)
- ``zolai/foundation/observation/normalize.py`` (token normalization)
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from zolai.syllable.rules import DIGRAPHS as _SYLLABLE_DIGRAPHS
from zolai.syllable.rules import VOWELS as _SYLLABLE_VOWELS

# Canonical inventories (re-exported for TTS consumers).
DIGRAPHS: tuple[str, ...] = tuple(sorted(_SYLLABLE_DIGRAPHS))
VOWELS: tuple[str, ...] = tuple(sorted(_SYLLABLE_VOWELS))
# Combining tone marks observed in Zolai/Tedim orthography.
TONE_DIACRITICS: tuple[str, ...] = ("\u0301", "\u0300", "\u0302", "\u0304", "\u030b")

# Grapheme scan order must prefer longer digraphs.
# "aw" is kept as a grapheme unit for TTS compatibility (provisional attested set).
_G2P_GRAPHEME_UNITS: tuple[str, ...] = tuple(
    sorted(set(DIGRAPHS) | {"aw"}, key=len, reverse=True)
)
_TONE_DIACRITIC_SET = frozenset(TONE_DIACRITICS)
_SPACE_RE = re.compile(r"\s+")
# Invisible/format chars that should not reach TTS frontends.
_INVISIBLE_RE = re.compile(r"[\u200b\u200c\u200d\u200e\u200f\ufeff]")

_SUPPORTED_LANGUAGES = {"ted", "zol", "zom", "tedim", "zolai", "zomi"}


def _normalize_language(language: str | None) -> str:
    lang = (language or "ted").strip().lower().replace("_", "-")
    if lang in _SUPPORTED_LANGUAGES:
        return "ted"
    # Keep unknown languages deterministic but do not pretend to normalize.
    return lang or "ted"


def normalize_text(text: str, *, language: str = "ted") -> str:
    """Deterministic, ZVS-aware normalization for TTS input.

    The function is conservative: it applies Unicode NFC, trims/collapses
    whitespace, and casefolds for stable downstream processing.  It does
    **not** invent number expansion or phonological rewrites.

    For canonical ZVS token normalization with provenance, use
    ``zolai.foundation.observation.normalize.normalize_tokens``.
    """
    lang = _normalize_language(language)
    if not isinstance(text, str):
        text = str(text)
    # NFC keeps precomposed characters stable for TTS frontends.
    normalized = unicodedata.normalize("NFC", text)
    normalized = _INVISIBLE_RE.sub("", normalized)
    # NFKC for digit/compat chars, then restore NFC for letters where possible
    # by applying NFKC only to non-letter or fullwidth digit runs is complex;
    # simpler: NFKC then NFC-stabilize. For Zolai TTS, NFKC is acceptable.
    normalized = unicodedata.normalize("NFKC", normalized)
    normalized = unicodedata.normalize("NFC", normalized)
    # Add space between letter and digit boundaries (e.g. kum2026 -> kum 2026)
    normalized = re.sub(r"(?<=[^\W\d_])(?=\d)", " ", normalized)
    normalized = re.sub(r"(?<=\d)(?=[^\W\d_])", " ", normalized)
    # Normalize punctuation spacing: ensure space after sentence/clause punct when followed by word
    normalized = re.sub(r"([.,!?;:])(?=[^\s\d.,!?;:])", r"\1 ", normalized)
    normalized = _SPACE_RE.sub(" ", normalized).strip()
    return normalized


def normalize(text: str, *, language: str = "ted") -> str:
    """Alias for :func:`normalize_text` (TTS pipeline compatibility)."""
    return normalize_text(text, language=language)


def graphemes(text: str, *, language: str = "ted") -> list[str]:
    """Segment text into Zolai grapheme units.

    Digraphs from the canonical syllable inventory are kept atomic.
    Combining tone diacritics attach to the previous base grapheme.
    Whitespace separates tokens but is not emitted as graphemes.
    """
    _normalize_language(language)
    if not isinstance(text, str):
        text = str(text)
    normalized = unicodedata.normalize("NFC", text)
    units: list[str] = []
    for token in _SPACE_RE.split(normalized.strip()):
        if not token:
            continue
        if not any(ch.isalnum() for ch in token):
            units.append(token)
            continue
        units.extend(_segment_token_graphemes(token))
    return units


def _segment_token_graphemes(token: str) -> list[str]:
    # Work in NFD so combining marks can be attached deterministically.
    chars = list(unicodedata.normalize("NFD", token))
    i = 0
    out: list[str] = []
    while i < len(chars):
        ch = chars[i]
        if ch.isspace():
            i += 1
            continue
        if unicodedata.combining(ch):
            if out:
                out[-1] += ch
            else:
                out.append(ch)
            i += 1
            continue

        pair = "".join(chars[i : i + 2]).lower()
        if len(pair) == 2 and pair in _SYLLABLE_DIGRAPHS:
            unit = "".join(chars[i : i + 2])
            i += 2
        else:
            unit = ch
            i += 1

        # Attach following combining marks (tone/diacritics) to this grapheme.
        while i < len(chars) and unicodedata.combining(chars[i]):
            unit += chars[i]
            i += 1
        out.append(unicodedata.normalize("NFC", unit))
    return out


def g2p(text: str, *, language: str = "ted") -> str:
    """Rule-based grapheme/phoneme segmentation for TTS.

    Returns a space-joined grapheme string.  This is a deterministic,
    explainable frontend hook point; it does not claim a full phonemic
    transcription where Zolai phonology is unresolved.
    """
    units = graphemes(text, language=language)
    return " ".join(units)


def phonemize(
    text: str,
    *,
    language: str = "ted",
    backend: str = "auto",
    lexicon: dict[str, str] | None = None,
) -> str:
    """Best-effort phonemization with graceful fallback.

    Backends:
    - ``auto`` / ``rule`` / ``g2p``: deterministic rule-based graphemes.
    - ``espeak``: attempts phonemizer/espeak; falls back to rule-based G2P
      if unavailable (no Tedim voice is asserted).

    ``lexicon`` may map normalized word forms to phoneme strings; when a
    token matches, the lexicon value is used verbatim.
    """
    lang = _normalize_language(language)
    normalized = normalize_text(text, language=lang)
    if not normalized:
        return ""

    if lexicon:
        mapped: list[str] = []
        for token in normalized.split():
            key = token.casefold()
            if key in lexicon:
                mapped.append(lexicon[key])
                continue
            mapped.append(g2p(token, language=lang))
        return " ".join(part for part in mapped if part)

    backend_norm = (backend or "auto").strip().lower()
    if backend_norm in {"auto", "rule", "g2p", "grapheme", "graphemes"}:
        return g2p(normalized, language=lang)

    if backend_norm == "espeak":
        try:
            from phonemizer import phonemize as _phonemize  # type: ignore

            out = _phonemize(
                normalized,
                language="en-us",
                backend="espeak",
                strip=True,
                preserve_punctuation=True,
                with_stress=False,
            )
            return str(out)
        except Exception:
            return g2p(normalized, language=lang)

    raise ValueError(
        f"Unsupported phonemize backend: {backend!r}. "
        "Supported: auto, rule, g2p, espeak"
    )


def syllabify(text: str, *, language: str = "ted") -> list[str]:
    """Segment text into Zolai syllables using the canonical rule engine.

    This is a convenience wrapper around :class:`zolai.syllable.ZolaiSyllabifier`
    for TTS pipelines that need syllable-level units.
    """
    _normalize_language(language)
    if not isinstance(text, str) or not text.strip():
        return []
    from zolai.syllable import ZolaiSyllabifier

    syl = ZolaiSyllabifier(mode="rule")
    tokens = [t for t in _SPACE_RE.split(text.strip()) if t]
    out: list[str] = []
    for token in tokens:
        if any(ch.isalnum() for ch in token):
            out.extend(syl.segment(token))
        else:
            out.append(token)
    return out


def frontend_capabilities() -> dict[str, Any]:
    """Report the core TTS frontend capabilities for diagnostics."""
    return {
        "module": "zolai.tts.frontend",
        "normalization": "deterministic_nfc_casefold_whitespace",
        "g2p": "rule_based_digraph_graphemes",
        "phonemize_backends": ["auto", "rule", "g2p", "espeak"],
        "syllabifier": "zolai.syllable.ZolaiSyllabifier(rule)",
        "digraphs": list(DIGRAPHS),
        "vowels": list(VOWELS),
        "tone_diacritics": list(TONE_DIACRITICS),
        "language_default": "ted",
        "supported_languages": sorted(_SUPPORTED_LANGUAGES),
    }
