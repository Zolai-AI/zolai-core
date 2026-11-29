"""Teaching analysis layer — evidence-gated linguistic analysis of Zolai text.

``ZolaiAnalyzer.analyze(text)`` runs the ZVS validator, syllable segmentation,
POS tagging, morphology, dictionary lookup and RAG retrieval, then gates each
finding on evidence so no unsupported claim is surfaced as fact.

Engine access is lazy and best-effort: the :class:`FoundationAnalyzer`
orchestrates the Zolai syllable/POS/morphology engines, but each is wrapped in
``try`` so analysis degrades gracefully (reporting what it can) rather than
failing when an engine or its optional dependency is unavailable.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from ..api.zvs_checker import check_zvs_compliance
from ..knowledge.rag_contract import ZolaiRAG
from ..shared.clock import stamp

logger = logging.getLogger(__name__)

#: Zolai vowel groups used by the built-in syllable fallback counter.
_VOWEL_GROUPS = re.compile(r"[aeiouAEIOUɨɨə]+")

#: Conservative POS hint map for closed-class function words that appear
#: frequently enough to tag without a trained model.
_FUNCTION_POS: dict[str, str] = {
    "in": "ADP",  # ergative / instrumental marker
    "a": "DET",
    "na": "PART",  # possessive / noun-maker
    "hi": "PART",  # sentence-final particle
    "hiam": "PART",  # question marker
    "lo": "PART",  # negation (literary)
    "aw": "INTJ",  # yes
    "ai": "INTJ",  # no
    "leh": "PART",
    "diam": "PART",
    "tua": "DET",
    "ka": "PRON",
    "na_": "PRON",
}


class ZolaiAnalyzer:
    """Evidence-gated analyzer for a single Zolai text.

    Usage:
        analyzer = ZolaiAnalyzer()
        report = analyzer.analyze("Pasian in gam a piangsak hi")
    """

    def __init__(self, rag_top_k: int = 5) -> None:
        self.rag_top_k = rag_top_k
        self._foundation = None

    # ── lazy engine access ────────────────────────────────────────────

    @property
    def _engines(self):
        """Lazily build a FoundationAnalyzer (engines init on first use)."""
        if self._foundation is None:
            try:
                from ..foundation.analysis import FoundationAnalyzer

                self._foundation = FoundationAnalyzer()
            except Exception as exc:  # pragma: no cover — engine optional
                logger.debug("FoundationAnalyzer unavailable: %s", exc)
                self._foundation = False  # sentinel: do not retry
        return self._foundation or None

    # ── syllable ──────────────────────────────────────────────────────

    def _syllables(self, text: str) -> dict[str, Any]:
        words = _words(text)
        counts: dict[str, int] = {}
        engines = self._engines
        for w in words:
            count = None
            if engines is not None:
                try:
                    syll = engines.syllabifier.segment(w)
                    count = len(syll) if syll else None
                except Exception:
                    count = None
            if count is None:
                count = _fallback_syllables(w)
            counts[w] = count
        return {
            "per_word": counts,
            "total_words": len(words),
            "total_syllables": sum(counts.values()),
            "engine": "foundation" if engines is not None else "fallback",
        }

    # ── POS ───────────────────────────────────────────────────────────

    def _pos(self, text: str) -> dict[str, Any]:
        words = _words(text)
        tagged: dict[str, str] = {}
        engines = self._engines
        for w in words:
            tag = None
            if engines is not None:
                try:
                    tag = engines.pos_tagger.tag(w)
                except Exception:
                    tag = None
            if not tag:
                tag = _FUNCTION_POS.get(w.lower(), "NOUN")
            tagged[w] = tag
        return {"per_word": tagged, "engine": "foundation" if engines is not None else "fallback"}

    # ── morphology ────────────────────────────────────────────────────

    def _morphology(self, text: str) -> dict[str, Any]:
        words = _words(text)
        results: dict[str, dict[str, Any]] = {}
        engines = self._engines
        for w in words:
            entry: dict[str, Any] = {"stem": w, "prefix": "", "suffix": "", "pos": "X"}
            if engines is not None:
                try:
                    morph = engines.morphology.analyze(w)
                    entry = {
                        "stem": morph.get("stem", w),
                        "prefix": morph.get("prefix", ""),
                        "suffix": morph.get("suffix", ""),
                        "pos": morph.get("POS", "X"),
                        "morphemes": morph.get("morphemes", []),
                    }
                except Exception:
                    pass
            results[w] = entry
        return {"per_word": results, "engine": "foundation" if engines is not None else "fallback"}

    # ── dictionary ────────────────────────────────────────────────────

    def _dictionary(self, text: str) -> dict[str, Any]:
        """Look up each word in the database dictionary; evidence-gated.

        A word is only marked ``attested`` when a real dictionary row matches
        (evidence).  Unknown words are reported as ``unattested`` — never
        invented.
        """
        words = _words(text)
        entries: dict[str, dict[str, Any]] = {}
        try:
            from ..data.database import get_manager

            db = get_manager()
        except Exception as exc:  # pragma: no cover — DB optional in unit env
            logger.debug("dictionary DB unavailable: %s", exc)
            return {
                "per_word": {w: {"attested": False, "error": "db_unavailable"} for w in words},
                "engine": "unavailable",
                "evidence_gated": True,
            }

        for w in words:
            try:
                rows = db.lookup_word(w)
            except Exception:
                rows = []
            if rows:
                r = rows[0]
                entries[w] = {
                    "attested": True,
                    "english": r.get("english_clean") or r.get("english", ""),
                    "pos": r.get("pos", ""),
                    "source": r.get("source", ""),
                }
            else:
                entries[w] = {"attested": False, "english": "", "pos": "", "source": ""}
        return {
            "per_word": entries,
            "engine": "database",
            "evidence_gated": True,
            "attested_count": sum(1 for e in entries.values() if e["attested"]),
        }

    # ── RAG ───────────────────────────────────────────────────────────

    def _rag(self, text: str) -> dict[str, Any]:
        """Retrieve structured evidence; empty results are reported as such."""
        try:
            rag = ZolaiRAG()
            pack = rag.retrieve(text, top_k=self.rag_top_k)
        except Exception as exc:  # pragma: no cover — RAG optional
            logger.debug("RAG unavailable: %s", exc)
            return {"hits": [], "total": 0, "engine": "unavailable", "evidence_gated": True}
        hits = []
        for cat in ("vocabulary", "grammar", "phrases", "bible", "zvs", "context"):
            for e in getattr(pack, cat, []):
                hits.append(
                    {
                        "id": e.id,
                        "text": e.text,
                        "source": e.source,
                        "type": e.type,
                        "confidence": e.confidence,
                    }
                )
        return {
            "hits": hits,
            "total": pack.total(),
            "engine": "rag",
            "evidence_gated": True,
        }

    # ── public API ────────────────────────────────────────────────────

    def analyze(self, text: str) -> dict[str, Any]:
        """Run the full analysis pipeline over ``text``.

        Returns a report dict with per-domain results plus an
        ``evidence_gated`` summary: ``all_attested`` is True only when every
        dictionary-checkable word has dictionary attestation.
        """
        clean = (text or "").strip()
        words = _words(clean)

        report: dict[str, Any] = {
            "text": clean,
            "word_count": len(words),
            "timestamp": stamp(),
        }

        # 1. ZVS validator (rule-based, always reported)
        try:
            report["zvs"] = check_zvs_compliance(clean)
        except Exception as exc:  # pragma: no cover
            logger.exception("ZVS check failed")
            report["zvs"] = {
                "is_compliant": True,
                "violations": [],
                "corrected_text": clean,
                "error": str(exc),
            }

        # 2. Syllables
        report["syllables"] = self._syllables(clean)

        # 3. POS
        report["pos"] = self._pos(clean)

        # 4. Morphology
        report["morphology"] = self._morphology(clean)

        # 5. Dictionary (evidence-gated)
        report["dictionary"] = self._dictionary(clean)

        # 6. RAG (evidence-gated)
        report["rag"] = self._rag(clean)

        # Evidence gate summary
        dict_report = report["dictionary"]
        checkable = [w for w in words if w.lower() not in _FUNCTION_POS]
        attested = sum(
            1
            for w in checkable
            if dict_report.get("per_word", {}).get(w, {}).get("attested")
        )
        report["evidence_gated"] = {
            "all_attested": attested == len(checkable) if checkable else True,
            "checkable_words": len(checkable),
            "attested_words": attested,
            "min_tiers_met": bool(report["rag"]["total"] > 0 or attested > 0),
        }
        report["ok"] = report["evidence_gated"]["all_attested"]
        return report


# ── helpers ───────────────────────────────────────────────────────────


def _words(text: str) -> list[str]:
    """Tokenise ``text`` into alphabetic word tokens (lower-cased)."""
    return [m.group(0).lower() for m in re.finditer(r"[A-Za-zɨə]+", text)]


def _fallback_syllables(word: str) -> int:
    """Rough vowel-group syllable count used when the syllabifier is absent."""
    groups = _VOWEL_GROUPS.findall(word)
    return max(1, len(groups)) if word else 0
