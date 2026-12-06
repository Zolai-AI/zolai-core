"""
IPA↔Zolai/Tedim (CTD) phonetic bridge.

Maps International Phonetic Alphabet (IPA) symbols to Zolai/Tedim orthography
following ZVS 2018 conventions. Supports tone marking for CTD (Central Tedim
Dialect) phonology.

All mappings are marked as research-grounded: values without an explicit source
citation should be treated as provisional pending linguist verification.
"""

from __future__ import annotations

from typing import Final

# ---------------------------------------------------------------------------
# Consonant mappings: IPA → Zolai grapheme
# ---------------------------------------------------------------------------
# Source: ZVS 2018 orthography, zolai-core/docs/ZOLAI_SYLLABLE_DESIGN.md §2.1
IPA_ZOLAI_MAP: Final[dict[str, str]] = {
    # Plosives
    "p": "p",      # voiceless bilabial plosive
    "pʰ": "ph",    # aspirated voiceless bilabial plosive
    "b": "b",      # voiced bilabial plosive
    "t": "t",      # voiceless alveolar plosive
    "tʰ": "th",    # aspirated voiceless alveolar plosive
    "d": "d",      # voiced alveolar plosive
    "k": "k",      # voiceless velar plosive
    "kʰ": "kh",    # aspirated voiceless velar plosive
    "g": "g",      # voiced velar plosive
    "ʔ": "'",      # glottal stop
    # Affricates
    "tʃ": "ch",    # voiceless postalveolar affricate
    "dʒ": "j",     # voiced postalveolar affricate
    # Fricatives
    "f": "f",      # voiceless labiodental fricative
    "v": "v",      # voiced labiodental fricative
    "s": "s",      # voiceless alveolar fricative
    "z": "z",      # voiced alveolar fricative
    "ʃ": "sh",     # voiceless postalveolar fricative
    "ʒ": "zh",     # voiced postalveolar fricative
    "h": "h",      # voiceless glottal fricative
    # Nasals
    "m": "m",      # bilabial nasal
    "n": "n",      # alveolar nasal
    "ɲ": "ny",     # palatal nasal
    "ŋ": "ng",     # velar nasal
    # Liquids
    "l": "l",      # alveolar lateral approximant
    "r": "r",      # alveolar approximant/trill
    # Approximants
    "w": "w",      # labial-velar approximant
    "j": "y",      # palatal approximant
}

# ---------------------------------------------------------------------------
# Vowel mappings: IPA → Zolai grapheme
# ---------------------------------------------------------------------------
# Source: ZVS 2018 orthography, zolai-core/docs/ZOLAI_SYLLABLE_DESIGN.md §2.1
IPA_ZOLAI_MAP.update({
    # Monophthongs
    "i": "i",      # close front unrounded vowel
    "e": "e",      # close-mid front unrounded vowel
    "ɛ": "e",      # open-mid front unrounded vowel (allophone of /e/)
    "ə": "u",      # schwa (written as 'u' in unstressed position)
    "ɐ": "a",      # near-open central vowel
    "a": "a",      # open front unrounded vowel
    "ɔ": "o",      # open-mid back rounded vowel
    "o": "o",      # close-mid back rounded vowel
    "u": "u",      # close back rounded vowel
    # Diphthongs
    "ai": "ai",    # diphthong /ai/
    "au": "au",    # diphthong /au/
    "ei": "ei",    # diphthong /ei/
    "ou": "ou",    # diphthong /ou/
    "ia": "ia",    # diphthong /ia/
    "ua": "ua",    # diphthong /ua/
})

# ---------------------------------------------------------------------------
# Reverse map: Zolai grapheme → IPA
# ---------------------------------------------------------------------------
ZOLAI_IPA_MAP: Final[dict[str, str]] = {v: k for k, v in IPA_ZOLAI_MAP.items()}

# ---------------------------------------------------------------------------
# Tone mappings: CTD (Central Tedim Dialect)
# ---------------------------------------------------------------------------
# Zolai is a tone language. ZVS 2018 does not mark tone in orthography;
# these are research-level annotations for IPA round-tripping.
IPA_TO_ZOLAI_TONES: Final[dict[str, str]] = {
    "˥": "5",   # extra high tone (level 5)
    "˦": "4",   # high tone (level 4)
    "˧": "3",   # mid tone (level 3)
    "˨": "2",   # low tone (level 2)
    "˩": "1",   # extra low tone (level 1)
    "˦˥": "45", # rising high-extrahigh
    "˨˩": "21", # falling low-extralow
    "˧˦": "34", # rising mid-high
}

ZOLAI_TONE_TO_IPA: Final[dict[str, str]] = {v: k for k, v in IPA_TO_ZOLAI_TONES.items()}

# ---------------------------------------------------------------------------
# Bridge functions
# ---------------------------------------------------------------------------

def ipa_to_zolai(ipa_text: str, apply_tones: bool = True) -> str:
    """
    Convert IPA transcription to Zolai/Tedim orthography.

    Args:
        ipa_text: IPA string to convert.
        apply_tones: If True, append tone numbers after syllables.

    Returns:
        Zolai orthography string. Unmapped IPA segments are preserved
        verbatim and marked with brackets for review.

    Notes:
        This is a research-level mapping. Consonant and vowel values follow
        ZVS 2018 where attested; tone mappings are provisional and require
        linguist verification.
    """
    result: list[str] = []
    i = 0
    while i < len(ipa_text):
        # Try longest match first (up to 3 chars for affricates/diphthongs)
        matched = False
        for length in (3, 2, 1):
            segment = ipa_text[i : i + length]
            if segment in IPA_ZOLAI_MAP:
                result.append(IPA_ZOLAI_MAP[segment])
                i += length
                matched = True
                break
        if not matched:
            # Tone marks: capture and annotate
            if ipa_text[i] in IPA_TO_ZOLAI_TONES and apply_tones:
                if result:
                    result[-1] += IPA_TO_ZOLAI_TONES[ipa_text[i]]
                i += 1
            elif ipa_text[i] in "ˌˈ":
                # Primary/secondary stress - omit in orthography
                i += 1
            elif ipa_text[i] in "ː":
                # Length mark - omit
                i += 1
            elif ipa_text[i] in "̩":
                # Syllabic mark - omit
                i += 1
            else:
                # Unmapped: preserve verbatim with bracket flag
                result.append(f"[{ipa_text[i]}]")
                i += 1
    return "".join(result)


def zolai_to_ipa(zolai_text: str, include_tones: bool = False) -> str:
    """
    Convert Zolai/Tedim orthography to IPA transcription.

    Args:
        zolai_text: Zolai string to convert.
        include_tones: If True, include tone numbers as IPA tone marks.

    Returns:
        IPA string. Unmapped Zolai segments are preserved verbatim.

    Notes:
        This is a research-level mapping. Tone numbers (1-5) in Zolai text
        are converted to IPA tone marks when include_tones is True.
    """
    result: list[str] = []
    i = 0
    while i < len(zolai_text):
        # Try longest match first
        matched = False
        for length in (3, 2, 1):
            segment = zolai_text[i : i + length]
            if segment in ZOLAI_IPA_MAP:
                result.append(ZOLAI_IPA_MAP[segment])
                i += length
                matched = True
                break
        if not matched:
            # Tone digits: convert to IPA tone marks
            if zolai_text[i] in ZOLAI_TONE_TO_IPA and include_tones:
                if result:
                    result[-1] += ZOLAI_TONE_TO_IPA[zolai_text[i]]
                i += 1
            else:
                # Unmapped: preserve verbatim
                result.append(zolai_text[i])
                i += 1
    return "".join(result)


def apply_tone_marks(text: str, tone_map: dict[str, str] | None = None) -> str:
    """Apply tone numbers to a Zolai string based on a custom mapping."""
    tone_map = tone_map or ZOLAI_TONE_TO_IPA
    result = []
    for ch in text:
        result.append(tone_map.get(ch, ch))
    return "".join(result)


def remove_tone_marks(text: str) -> str:
    """Remove tone digits (1-5) from a Zolai string."""
    return "".join(ch for ch in text if ch not in "12345")


# ---------------------------------------------------------------------------
# Convenience: round-trip check
# ---------------------------------------------------------------------------

def round_trip_ipa_zolai(ipa_text: str) -> tuple[str, str, bool]:
    """
    Perform IPA → Zolai → IPA round-trip.

    Returns:
        (zolai_orthography, round_tripped_ipa, is_stable)
        is_stable is True if round-tripped IPA matches input (ignoring
        tone marks and length).
    """
    zolai = ipa_to_zolai(ipa_text, apply_tones=False)
    back = zolai_to_ipa(zolai, include_tones=False)
    # Normalize: remove tone marks and length for comparison
    def normalize(s: str) -> str:
        return "".join(c for c in s if c not in "ːˈˌ˥˦˧˨˩12345[]")
    is_stable = normalize(back) == normalize(ipa_text)
    return zolai, back, is_stable
