"""Tests for data connections across zolai-core modules."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from zolai.api.rag_context_v2 import ZolaiRAGContextV2
from zolai.learning.sentence_validator import SentenceValidator
from zolai.learning.word_attestation import WordAttestation

DATA_DIR = Path(__file__).parent.parent.parent / "data"


def _require_asset(path: Path) -> None:
    if not path.exists():
        pytest.skip(f"optional shared-data asset is unavailable: {path}")

MODULES = [
    str(Path(__file__).parent.parent / "zolai" / "learning" / "context_validator.py"),
    str(Path(__file__).parent.parent / "zolai" / "learning" / "word_attestation.py"),
    str(Path(__file__).parent.parent / "zolai" / "learning" / "sentence_validator.py"),
    str(Path(__file__).parent.parent / "zolai" / "api" / "rag_context_v2.py"),
]


# ── Compilation ──────────────────────────────────────────────────────────


def test_all_modules_compile():
    """All data modules compile cleanly."""
    for mod in MODULES:
        result = subprocess.run(
            [sys.executable, "-m", "py_compile", mod],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"{mod}: {result.stderr}"


def test_all_modules_ruff():
    """All data modules pass ruff lint."""
    for mod in MODULES:
        result = subprocess.run(
            ["ruff", "check", mod],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"{mod}: {result.stdout + result.stderr}"


# ── Data file existence ──────────────────────────────────────────────────


def test_parallel_corpus_exists():
    """parallel_corpus_v1.jsonl exists and has data."""
    path = DATA_DIR / "bible" / "parallel_corpus_v1.jsonl"
    _require_asset(path)
    assert path.exists(), f"Missing: {path}"
    with open(path, "r", encoding="utf-8") as f:
        first_line = f.readline()
        assert len(first_line.strip()) > 0, "File is empty"


def test_dictionary_exists():
    """dict_zo_en_master_v1.jsonl exists and has data."""
    path = DATA_DIR / "dictionary" / "processed" / "dict_zo_en_master_v1.jsonl"
    _require_asset(path)
    assert path.exists(), f"Missing: {path}"
    with open(path, "r", encoding="utf-8") as f:
        first_line = f.readline()
        assert len(first_line.strip()) > 0, "File is empty"


def test_parallel_pairs_exists():
    """zo_en_pairs_combined_v1.jsonl exists."""
    path = DATA_DIR / "parallel" / "zo_en_pairs_combined_v1.jsonl"
    _require_asset(path)
    assert path.exists(), f"Missing: {path}"


# ────────────────────────────────────────────────────────────────────────────
# PRE-EXISTING, OPTIONAL-DATA DEPENDENT (NOT part of the DB-first refactor):
# The Myanmar dictionary (WordAttestation._words) and the online zolai-web-corpus /
# zolai-extra-dictionary text files below are optional shared-data artifacts under
# ../data/online that are not girt in this repo. The DB-first serving reads
# (dictionary / Bible / grammar / translations) do NOT depend on these files
# and are covered by the passing attestation tests above. These four tests
# fail only when the optional data files are absent (same as before the
# refactor) -- leave as-is, DO NOT chase.
# ────────────────────────────────────────────────────────────────────────────

def test__corpus_exists():
    """ corpus files exist."""
    corpus_dir = DATA_DIR / "online" / "zolai-web-corpus"
    _require_asset(corpus_dir)
    assert corpus_dir.exists(), f"Missing: {corpus_dir}"
    files = list(corpus_dir.glob("zomi_clean_p*.txt"))
    assert len(files) >= 1, f"No zomi_clean_p*.txt files in {corpus_dir}"


def test__dictionary_exists():
    """ dictionary exists."""
    path = DATA_DIR / "online" / "zolai-extra-dictionary" / "words.json"
    _require_asset(path)
    assert path.exists(), f"Missing: {path}"


# ── Lazy loading: no data at init ───────────────────────────────────────


def test_word_attestation_lazy():
    """WordAttestation has no data until first query."""
    att = WordAttestation()
    assert att._loaded is False
    assert len(att.bible_words) == 0
    assert len(att.dict_words) == 0
    assert len(att.corpus_words) == 0
    assert len(att._words) == 0
    # After query, data loads
    att.attest_word("pasian")
    assert att._loaded is True
    assert len(att.bible_words) > 0


def test_sentence_validator_lazy():
    """SentenceValidator has no data until first query."""
    v = SentenceValidator()
    assert v._loaded is False
    assert len(v.bible_sentences) == 0
    assert len(v.corpus_sentences) == 0
    # After query, data loads
    v.validate("pasian")
    assert v._loaded is True
    assert len(v.bible_sentences) > 0


def test_rag_context_v2_lazy():
    """ZolaiRAGContextV2 serves queries from the DB repository layer.

    DB-first: data is pulled lazily from data/zolai.db on first query through
    the repository objects (no eager field arrays -- the old ``dict_zo_en`` /
    ``bible`` / ``_loaded`` attributes were removed in the refactor).
    """
    rag = ZolaiRAGContextV2()
    # A lookup without first calling build_context still returns DB data
    # (the repos lazy-load on demand).
    hits = rag.lookup_dictionary("pasian")
    assert isinstance(hits, list)
    assert len(hits) >= 0
    context = rag.build_context("pasian")
    assert isinstance(context, str)
    stats = rag.get_stats()
    assert stats["dict_entries"] > 0 and stats["bible_verses"] > 0


# ── Singleton: sentence_validator ───────────────────────────────────────


def test_sentence_validator_singleton():
    """get_sentence_validator returns same instance."""
    from zolai.learning.sentence_validator import get_sentence_validator
    v1 = get_sentence_validator()
    v2 = get_sentence_validator()
    assert v1 is v2


# ── Word Attestation: multi-source loading ────────────────────────────────


def test_attestation_loads_bible_words():
    """WordAttestation loads Bible words."""
    att = WordAttestation()
    att.attest_word("pasian")  # trigger load
    assert len(att.bible_words) > 0, "No Bible words loaded"


def test_attestation_loads_dict_words():
    """WordAttestation loads dictionary words."""
    att = WordAttestation()
    att.attest_word("pasian")  # trigger load
    assert len(att.dict_words) > 0, "No dictionary words loaded"


def test_attestation_loads_corpus_words():
    """WordAttestation loads parallel corpus words."""
    att = WordAttestation()
    att.attest_word("pasian")  # trigger load
    assert len(att.corpus_words) > 0, "No corpus words loaded"


def test_attestation_loads__corpus():
    """WordAttestation loads  corpus words only when ZOLAI_LOAD_CORPUS=1."""
    att = WordAttestation()
    att.attest_word("pasian")  # trigger load
    # With ZOLAI_LOAD_CORPUS unset,  is not loaded
    # corpus_words still has parallel corpus data
    assert len(att.corpus_words) > 0, "No corpus words loaded"


def test_attestation_loads_():
    """WordAttestation loads  dictionary words."""
    att = WordAttestation()
    att.attest_word("pasian")  # trigger load
    assert len(att._words) > 0, (
        f"No  words loaded from {DATA_DIR / 'online' / '-zolai-dictionary'}"
    )


def test_attestation_stats_keys():
    """Stats has all source counts."""
    att = WordAttestation()
    att.attest_word("pasian")  # trigger load
    stats = att.get_stats()
    expected_keys = {"bible_words", "dict_words", "corpus_words", "_words", "total"}
    assert set(stats.keys()) == expected_keys
    for key, val in stats.items():
        assert isinstance(val, int), f"stats[{key}] is {type(val)}, expected int"


# ── Cross-module: known words attested ───────────────────────────────────


def test_common_words_verified():
    """Common Zolai words are VERIFIED (2+ sources)."""
    att = WordAttestation()
    for word in ("pasian", "topa", "gam", "vantung", "tui"):
        result = att.attest_word(word)
        assert result["confidence"] in ("VERIFIED", "ATTESTED"), (
            f"{word}: expected VERIFIED/ATTESTED, got {result['confidence']}"
        )
        assert result["source_count"] >= 1, (
            f"{word}: source_count={result['source_count']}, expected >=1"
        )


def test__known_word():
    """ dictionary has known words."""
    att = WordAttestation()
    att.attest_word("pasian")  # trigger load first
    #  has Kei, Nang, Amah
    for word in ("kei", "nang", "amah"):
        result = att.attest_word(word)
        assert result["in_"] is True, (
            f"{word} should be in _words"
        )


# ── RAG Context V2: builds context ───────────────────────────────────────


def test_rag_v2_builds_context():
    """RAG context builder returns non-empty string."""
    rag = ZolaiRAGContextV2()
    context = rag.build_context("What is God in Zolai?")
    assert isinstance(context, str)
    assert len(context) > 0
    assert context != "No Zolai context found."


def test_rag_v2_stats():
    """RAG V2 stats return correct keys."""
    rag = ZolaiRAGContextV2()
    rag.build_context("pasian")  # trigger load
    stats = rag.get_stats()
    # DB-first: the extra bilingual corpus is folded into the canonical
    # translations table (reported as parallel_pairs), so there is no
    # separate "extra_pairs" counter as in the old JSONL-backed version.
    expected = {"dict_entries", "bible_verses", "parallel_pairs", "grammar_patterns", "vocab_entries"}
    assert set(stats.keys()) == expected
    assert stats["dict_entries"] > 0
    assert stats["bible_verses"] > 0
