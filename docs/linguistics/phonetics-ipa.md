# Zolai Phonetics & IPA

Canonical reference for Zolai/Tedim grapheme-to-IPA mapping and tone notation.

## Sources of Truth

- Wiki canonical: `zolai-wiki/linguistics/phonetics_ipa.md`
- Machine-readable: `zolai-core/data/phonetics/zolai_phonetics.json`
- Runtime helpers: `zolai/foundation/phonology.py`

## Runtime Usage

```python
from zolai.foundation.phonology import word_to_ipa, grapheme_to_ipa, TONE_IPA

word_to_ipa("ngai")      # "ŋai"
word_to_ipa("khua")      # "kʰua"
word_to_ipa("Zomi")      # "zomi"
word_to_ipa("Topa'")     # "topaʔ"
grapheme_to_ipa("ng")    # "ŋ"
TONE_IPA["T1"]           # {"label": "High", "ipa": "˥", "chao": "55"}
```

## Tokenization Rules

- Match digraphs before single letters: `ng`, `ph`, `th`, `kh`, `ch`, `hs`, `hl`, `hm`, `hn`.
- Apostrophe maps to glottal stop `ʔ`.
- Unknown alphabetic characters return `?` by default.
- Punctuation is preserved.
- Tone is usually unmarked in plain text; keep tone as explicit metadata when available.

## Tone Labels

| Tone | IPA | Chao | Description |
|---|---|---|---|
| T1 | ˥ | 55 | High level |
| T2 | ˧ | 33 | Mid level |
| T3 | ˩ | 11 | Low level |
| T4 | ˥˩ | 51 | Falling |

For ZVS 14-toneme analysis and full inventory, see the wiki canonical reference.
