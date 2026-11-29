"""Tests for zolai.tts frontend - the core integration surface for zolai-tts."""

from __future__ import annotations

from zolai.tts import (
    DIGRAPHS,
    TONE_DIACRITICS,
    VOWELS,
    g2p,
    graphemes,
    normalize,
    normalize_text,
    phonemize,
    syllabify,
)
from zolai.tts.frontend import frontend_capabilities


def test_digraphs_are_canonical():
    # Must match zolai.syllable.rules.DIGRAPHS (ZVS 2018 inventory).
    assert tuple(sorted(DIGRAPHS)) == DIGRAPHS
    assert "ng" in DIGRAPHS
    assert "kh" in DIGRAPHS
    assert "th" in DIGRAPHS
    assert len(DIGRAPHS) == 7


def test_vowels_are_canonical():
    assert tuple(sorted(VOWELS)) == VOWELS
    assert set("aeiou").issubset(set(VOWELS))


def test_normalize_text_is_deterministic():
    assert normalize_text("  Ka  Ram  A   Tam  ") == "Ka Ram A Tam"
    assert normalize("Ka Ram A Tam") == "Ka Ram A Tam"
    assert normalize_text("  ") == ""


def test_normalize_preserves_unicode_nfc():
    # Combining mark input should normalize to NFC.
    assert normalize_text("a\u0301") == "á"


def test_g2p_keeps_digraphs_atomic():
    # "ng" and "kh" are digraphs in Zolai; vowel sequences remain separate graphemes.
    out = g2p("ngaih khat")
    assert out.split() == ["ng", "a", "i", "h", "kh", "a", "t"]


def test_g2p_handles_punctuation_tokens():
    out = g2p("Ka, ram!")
    # Punctuation-only tokens are preserved as tokens.
    assert "Ka," in out or "," in out


def test_graphemes_returns_list():
    units = graphemes("ngaih")
    assert units == ["ng", "a", "i", "h"]


def test_phonemize_auto_uses_g2p():
    assert phonemize("ngaih", backend="auto") == g2p("ngaih")


def test_phonemize_lexicon_override():
    out = phonemize("Topa hong pai", lexicon={"topa": "t o p a"})
    assert out == "t o p a h o ng p a i"


def test_phonemize_espeak_falls_back_gracefully():
    # espeak/phonemizer may not be installed; fallback must be deterministic.
    out = phonemize("ka ram", backend="espeak")
    assert out == g2p("ka ram")


def test_phonemize_rejects_unknown_backend():
    try:
        phonemize("ka", backend="nope")
    except ValueError as exc:
        assert "Unsupported phonemize backend" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_frontend_capabilities_reports_contract():
    caps = frontend_capabilities()
    assert caps["module"] == "zolai.tts.frontend"
    assert "rule" in caps["phonemize_backends"]
    assert "ng" in caps["digraphs"]
    assert caps["language_default"] == "ted"


def test_syllabify_convenience():
    assert syllabify("piangsak") == ["piang", "sak"]
    assert syllabify("") == []
