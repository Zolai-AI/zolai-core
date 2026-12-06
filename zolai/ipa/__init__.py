"""
IPA↔Zolai/Tedim (CTD) bridge module.

Provides phonetic transcription mapping between International Phonetic Alphabet
(IPA) symbols and Zolai/Tedim orthography following ZVS 2018 conventions.
"""

from .bridge import (
    IPA_ZOLAI_MAP,
    ZOLAI_IPA_MAP,
    ipa_to_zolai,
    zolai_to_ipa,
    IPA_TO_ZOLAI_TONES,
    ZOLAI_TONE_TO_IPA,
    apply_tone_marks,
    remove_tone_marks,
)

__all__ = [
    "IPA_ZOLAI_MAP",
    "ZOLAI_IPA_MAP",
    "ipa_to_zolai",
    "zolai_to_ipa",
    "IPA_TO_ZOLAI_TONES",
    "ZOLAI_TONE_TO_IPA",
    "apply_tone_marks",
    "remove_tone_marks",
]
