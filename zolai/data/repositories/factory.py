"""Repository factory — one entry point for every data-access repository.

Two families, one registry:

* **SQLAlchemy repositories** (``BaseRepository`` subclasses) — full CRUD,
  version tracking and audit for the canonical tables. They take an ``Engine``
  from :func:`zolai.data.repositories.get_engine`.
* **Dual-engine driver repositories** (``RecordsRepository``,
  ``LexiconRepository``) — thin, request-scoped access over
  :mod:`zolai.data.db`, used by the read API surfaces.

Usage::

    from zolai.data.repositories import get_repository

    repo = get_repository("lexicon")
    repo.word("pasian")

    repo = get_repository("dictionary")   # SQLAlchemy family
    repo.get_by_id(1)

Pass ``db_path=`` to target an isolated SQLite store (tests, scratch files);
pass ``engine=`` to reuse an existing engine. ``db_path`` and ``engine`` are
mutually exclusive for the SQLAlchemy family. Listing names is available via
:func:`repository_names`.
"""

from __future__ import annotations

from typing import Any

from .desktop import DesktopRepository
from .lexicon import LexiconRepository
from .records import DictionaryDeleteRepository, RecordsRepository

#: Names handled by the dual-engine driver layer (zolai/data/db.py).
DRIVER_REPOSITORIES: dict[str, type] = {
    "records": RecordsRepository,
    "dictionary_delete": DictionaryDeleteRepository,
    "lexicon": LexiconRepository,
    "desktop": DesktopRepository,
}


def _sqlalchemy_classes() -> dict[str, type]:
    """Name → repository class, mirroring :func:`get_repositories` exactly.

    Import-time cheap: this only builds the mapping, never an engine.
    """
    from .accounts import UserAccountRepository
    from .alignment import AlignmentRepository
    from .assistant import AssistantFeedbackRepository
    from .auth import ApiKeysRepository, AuditTrailRepository
    from .bible import BibleAnalysisRepository, BibleRepository
    from .dictionary import DictionaryEnZoRepository, DictionaryRepository
    from .exercise import ExerciseRepository
    from .extended import (
        CorrectionRepository,
        GrammarInstructionRepository,
        KGRepository,
        KnowledgeVectorRepository,
        NgramRepository,
        ParticleRepository,
        SimbuRepository,
        TrainingValidationRepository,
        VerbRepository,
    )
    from .foundation import FOUNDATION_REPOSITORIES
    from .grammar import GrammarRepository, WordCollocationRepository
    from .knowledge import ClaimRepository, HypothesisRepository, KnowledgeVersionRepository
    from .observation import AttestationIndexRepository, ObservationRepository, WordStatsRepository
    from .phrase import PhraseRepository
    from .provenance import AuditRepository, ProvenanceRepository
    from .translation import TranslationRepository, WordAlignmentRepository
    from .vocabulary import VocabularyRepository, WordUsageRepository

    classes: dict[str, type] = {
        "alignment": AlignmentRepository,
        "api_keys": ApiKeysRepository,
        "user_accounts": UserAccountRepository,
        "assistant_feedback": AssistantFeedbackRepository,
        "attestation_index": AttestationIndexRepository,
        "audit": AuditRepository,
        "audit_trail": AuditTrailRepository,
        "bible": BibleRepository,
        "bible_analysis": BibleAnalysisRepository,
        "claims": ClaimRepository,
        "corrections": CorrectionRepository,
        "dictionary": DictionaryRepository,
        "dictionary_en_zo": DictionaryEnZoRepository,
        "exercise": ExerciseRepository,
        "grammar": GrammarRepository,
        "grammar_instructions": GrammarInstructionRepository,
        "hypotheses": HypothesisRepository,
        "kg": KGRepository,
        "knowledge_vectors": KnowledgeVectorRepository,
        "knowledge_versions": KnowledgeVersionRepository,
        "ngram": NgramRepository,
        "observations": ObservationRepository,
        "particle_database": ParticleRepository,
        "phrase": PhraseRepository,
        "provenance": ProvenanceRepository,
        "simbu": SimbuRepository,
        "training_validation": TrainingValidationRepository,
        "translation": TranslationRepository,
        "verb_database": VerbRepository,
        "vocabulary": VocabularyRepository,
        "word_alignment": WordAlignmentRepository,
        "word_collocation": WordCollocationRepository,
        "word_observation_stats": WordStatsRepository,
        "word_usage": WordUsageRepository,
    }
    # Foundation repositories: same names the __init__ factory uses.
    classes.update(FOUNDATION_REPOSITORIES)
    return classes


def get_repository(
    name: str, *, db_path: Any = None, engine: Any = None, connector: Any = None
) -> Any:
    """Return a repository instance by domain name.

    Raises ``KeyError`` with the valid names when the name is unknown — the
    factory is the only sanctioned way for API/feature code to reach a
    repository; modules must not open their own connections.

    ``connector`` is accepted by the ``desktop`` driver repository only:
    the desktop router injects its ``get_db`` so one seam keeps serving both
    the error-envelope tests and the event-loop-offload probe.
    """
    if name in DRIVER_REPOSITORIES:
        if engine is not None:
            raise ValueError(f"repository {name!r} takes db_path=, not engine=")
        if connector is not None:
            if name != "desktop":
                raise ValueError(f"repository {name!r} does not accept connector=")
            return DesktopRepository(db_path, connector=connector)
        return DRIVER_REPOSITORIES[name](db_path)

    classes = _sqlalchemy_classes()
    if name not in classes:
        raise KeyError(
            f"unknown repository {name!r}; valid names: {', '.join(repository_names())}"
        )
    if db_path is not None and engine is not None:
        raise ValueError("pass either db_path= or engine=, not both")
    if engine is None:
        from . import get_engine as _get_engine

        engine = _get_engine(db_path)
    return classes[name](engine)


def repository_names() -> list[str]:
    """Every name :func:`get_repository` accepts (both families)."""
    return sorted(set(DRIVER_REPOSITORIES) | set(_sqlalchemy_classes()))


__all__ = ["get_repository", "repository_names", "DRIVER_REPOSITORIES"]
