"""Zolai 1-gram, 2-gram, and 3-gram prediction tables.

Builds unigram, bigram, and trigram count tables from the canonical Zolai
corpus in SQLite (``bible_verses``, ``translations``, ``articles``,
``vocabulary``, ``dictionary``), falling back to legacy dictionary/wordlist
files only when the database has no corpus rows. Output is stored in the
``ngram`` table (DB-first) and exported to ``ngrams.jsonl`` for downstream
tooling. Prediction reads come from the repository layer, never raw JSONL.
"""
from __future__ import annotations

import functools
import heapq
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text

from ..config import config
from ..data.repositories import get_engine
from ..data.repositories.extended import NgramRepository
from ..data.schema_v2 import ensure_schema_v2

ART = config.paths.data_knowledge
DICT = config.paths.data / "dictionary" / "processed" / "dict_master_v2.json"
WORDLISTS = config.paths.root.parent / "zolai-wiki" / "vocabulary" / "wordlists"

_WORD = re.compile(r"[a-zA-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F'’-]*")

# Bounded lookup index cache keyed by (id(tables), len(u), len(b), len(t)).
_INDEX_CACHE: dict[
    tuple[int, int, int, int],
    tuple[
        list[tuple[str, int]],
        dict[str, list[tuple[str, int]]],
        dict[tuple[str, str], list[tuple[str, int]]],
    ],
] = {}


def _tokenize(text_value: str) -> list[str]:
    """Extract lowercase Zolai/Latin word tokens from text."""
    out: list[str] = []
    for raw in _WORD.findall(text_value.lower()):
        tok = raw.strip("'-’")
        if tok and len(tok) <= 30:
            out.append(tok)
    return out


def _add_sequence(
    toks: list[str],
    unigrams: Counter[str],
    bigrams: Counter[tuple[str, str]],
    trigrams: Counter[tuple[str, str, str]],
) -> None:
    if not toks:
        return
    unigrams.update(toks)
    if len(toks) >= 2:
        bigrams.update(zip(toks, toks[1:]))
    if len(toks) >= 3:
        trigrams.update(zip(toks, toks[1:], toks[2:]))


def _collect_from_db(
    engine: Any,
    unigrams: Counter[str],
    bigrams: Counter[tuple[str, str]],
    trigrams: Counter[tuple[str, str, str]],
) -> int:
    """Populate n-gram counters from canonical SQLite corpus tables."""
    inspector = sa_inspect(engine)
    existing = set(inspector.get_table_names())
    doc_count = 0

    queries: list[tuple[str, str]] = []
    if "bible_verses" in existing:
        cols = {c["name"] for c in inspector.get_columns("bible_verses")}
        if "zo_tdb77" in cols:
            queries.append(
                ("bible_verses.zo_tdb77", "SELECT zo_tdb77 FROM bible_verses WHERE zo_tdb77 IS NOT NULL")
            )
        if "zo_tedim2010" in cols:
            queries.append(
                (
                    "bible_verses.zo_tedim2010",
                    "SELECT zo_tedim2010 FROM bible_verses WHERE zo_tedim2010 IS NOT NULL",
                )
            )
    if "translations" in existing:
        queries.append(
            (
                "translations.source",
                "SELECT source FROM translations WHERE source IS NOT NULL AND direction LIKE 'zo%'",
            )
        )
        queries.append(
            (
                "translations.target",
                "SELECT target FROM translations WHERE target IS NOT NULL AND direction LIKE '%zo'",
            )
        )
    if "articles" in existing:
        queries.append(
            (
                "articles.content",
                "SELECT content FROM articles WHERE content IS NOT NULL AND language = 'zolai'",
            )
        )

    with engine.connect() as conn:
        for _name, sql in queries:
            for (txt,) in conn.execute(text(sql)):
                if not txt:
                    continue
                doc_count += 1
                _add_sequence(_tokenize(str(txt)), unigrams, bigrams, trigrams)

        if "vocabulary" in existing:
            cols = {c["name"] for c in inspector.get_columns("vocabulary")}
            if "headword" in cols:
                freq_col = "frequency" if "frequency" in cols else "1"
                for headword, freq in conn.execute(
                    text(f"SELECT headword, {freq_col} FROM vocabulary WHERE headword IS NOT NULL")
                ):
                    for tok in _tokenize(str(headword)):
                        unigrams[tok] += max(1, int(freq or 1))

        if "dictionary" in existing:
            cols = {c["name"] for c in inspector.get_columns("dictionary")}
            if "zolai" in cols:
                for (headword,) in conn.execute(
                    text("SELECT zolai FROM dictionary WHERE zolai IS NOT NULL")
                ):
                    for tok in _tokenize(str(headword)):
                        unigrams[tok] += 1

    return doc_count


def _collect_from_files(
    unigrams: Counter[str],
    bigrams: Counter[tuple[str, str]],
    trigrams: Counter[tuple[str, str, str]],
) -> int:
    """Fallback n-gram extraction from legacy JSON/TSV files when DB is empty."""
    doc_count = 0
    if DICT.exists():
        try:
            data = json.loads(DICT.read_text(encoding="utf-8"))
            for tok in data.keys():
                norm = tok.strip().lower()
                if 1 <= len(norm) <= 30:
                    unigrams[norm] += 1
        except Exception as e:
            print(f"  ! dict read failed: {e}")

    if WORDLISTS.exists():
        for tsv in sorted(WORDLISTS.glob("*.tsv")):
            try:
                lines = tsv.read_text(encoding="utf-8").splitlines()
            except Exception:
                continue
            for line in lines[1:]:
                if "\t" not in line:
                    continue
                cols = line.split("\t")
                head = cols[0].strip().lower()
                if head:
                    unigrams[head] += 1
                if len(cols) > 4 and cols[4].strip():
                    doc_count += 1
                    _add_sequence(_tokenize(cols[4].strip()), unigrams, bigrams, trigrams)
    return doc_count


def _prune_counter(
    counter: Counter,
    min_count: int,
    max_items: int,
) -> dict:
    """Filter items below ``min_count`` and keep the top ``max_items`` by count."""
    filtered = ((k, int(v)) for k, v in counter.items() if v >= min_count)
    if max_items > 0:
        top = heapq.nlargest(max_items, filtered, key=lambda item: item[1])
        return dict(top)
    return dict(sorted(filtered, key=lambda item: item[1], reverse=True))


def build_ngram_tables(
    out_dir=ART,
    *,
    db_path=None,
    min_unigram: int | None = None,
    min_bigram: int | None = None,
    min_trigram: int | None = None,
    max_unigrams: int = 120_000,
    max_bigrams: int = 250_000,
    max_trigrams: int = 250_000,
) -> Path:
    """Extract 1-grams, 2-grams, and 3-grams and persist to DB + JSONL."""
    unigrams: Counter[str] = Counter()
    bigrams: Counter[tuple[str, str]] = Counter()
    trigrams: Counter[tuple[str, str, str]] = Counter()

    engine = get_engine(db_path)
    ensure_schema_v2(engine)

    doc_count = _collect_from_db(engine, unigrams, bigrams, trigrams)
    if doc_count == 0 and not unigrams:
        doc_count = _collect_from_files(unigrams, bigrams, trigrams)

    # Auto-select sensible cutoffs: prune rare noise on multi-million-token
    # corpora while keeping everything on small fixtures.
    if min_unigram is None:
        min_unigram = 2 if doc_count >= 500 else 1
    if min_bigram is None:
        min_bigram = 4 if doc_count >= 500 else 1
    if min_trigram is None:
        min_trigram = 4 if doc_count >= 500 else 1

    pruned_unigrams = _prune_counter(unigrams, min_unigram, max_unigrams)
    pruned_bigrams = _prune_counter(bigrams, min_bigram, max_bigrams)
    pruned_trigrams = _prune_counter(trigrams, min_trigram, max_trigrams)

    tables = {
        "unigrams": pruned_unigrams,
        "bigrams": pruned_bigrams,
        "trigrams": pruned_trigrams,
    }
    _save_tables_to_db(tables, engine=engine)
    load_ngram_tables.cache_clear()
    _INDEX_CACHE.clear()

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "ngrams.jsonl"
    with out_path.open("w", encoding="utf-8") as f:
        for (a, b, c_tok), cnt in sorted(
            pruned_trigrams.items(), key=lambda x: x[1], reverse=True
        ):
            f.write(
                json.dumps(
                    {"type": "trigram", "a": a, "b": b, "c": c_tok, "count": cnt},
                    ensure_ascii=False,
                )
                + "\n"
            )
        for (a, b), cnt in sorted(
            pruned_bigrams.items(), key=lambda x: x[1], reverse=True
        ):
            f.write(
                json.dumps(
                    {"type": "bigram", "a": a, "b": b, "count": cnt},
                    ensure_ascii=False,
                )
                + "\n"
            )
        for tok, cnt in sorted(
            pruned_unigrams.items(), key=lambda x: x[1], reverse=True
        ):
            f.write(
                json.dumps(
                    {"type": "unigram", "word": tok, "count": cnt},
                    ensure_ascii=False,
                )
                + "\n"
            )

    print(
        f"ngram: {len(pruned_unigrams)} unigrams, {len(pruned_bigrams)} bigrams, "
        f"{len(pruned_trigrams)} trigrams -> DB + {out_path}"
    )
    return out_path


def _save_tables_to_db(
    tables: dict,
    keyed_bigrams: Counter | None = None,
    *,
    engine: Any = None,
) -> None:
    """Persist unigram/bigram/trigram tables to the ``ngram`` table."""
    if engine is None:
        engine = get_engine()
    ensure_schema_v2(engine)
    repo = NgramRepository(engine)
    unigrams = tables.get("unigrams", {})
    bigrams = dict(keyed_bigrams) if keyed_bigrams is not None else tables.get("bigrams", {})
    trigrams = tables.get("trigrams", {})
    repo.save_tables({"unigrams": unigrams, "bigrams": bigrams, "trigrams": trigrams})


@functools.lru_cache(maxsize=1)
def load_ngram_tables(path: str | None = None) -> dict[str, dict]:
    """Load ngram tables from the canonical ``ngram`` table.

    Returns ``{"unigrams": {w: cnt}, "bigrams": {(a, b): cnt}, "trigrams": {(a, b, c): cnt}}``.
    Returns empty dicts if the table is empty or unavailable.

    ``path`` is accepted only for backward compatibility with callers that used
    to pass a JSONL path; it is ignored and the DB is read instead.
    """
    try:
        engine = get_engine()
        ngram = NgramRepository(engine)
        tables = ngram.as_tables()
    except Exception:
        return {"unigrams": {}, "bigrams": {}, "trigrams": {}}
    return {
        "unigrams": tables.get("unigrams", {}),
        "bigrams": tables.get("bigrams", {}),
        "trigrams": tables.get("trigrams", {}),
    }


def _get_lookup_index(
    tables: dict[str, dict],
) -> tuple[
    list[tuple[str, int]],
    dict[str, list[tuple[str, int]]],
    dict[tuple[str, str], list[tuple[str, int]]],
]:
    """Build or fetch O(1) sorted lookup indexes for ``tables``."""
    unigrams = tables.get("unigrams", {})
    bigrams = tables.get("bigrams", {})
    trigrams = tables.get("trigrams", {})
    cache_key = (id(tables), len(unigrams), len(bigrams), len(trigrams))
    cached = _INDEX_CACHE.get(cache_key)
    if cached is not None:
        return cached

    sorted_unigrams = sorted(unigrams.items(), key=lambda x: x[1], reverse=True)

    bi_index: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for (a, b), cnt in bigrams.items():
        bi_index[a].append((b, cnt))
    for lst in bi_index.values():
        lst.sort(key=lambda x: x[1], reverse=True)

    tri_index: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for (a, b, c_tok), cnt in trigrams.items():
        tri_index[(a, b)].append((c_tok, cnt))
    for lst in tri_index.values():
        lst.sort(key=lambda x: x[1], reverse=True)

    if len(_INDEX_CACHE) >= 4:
        _INDEX_CACHE.clear()
    built = (sorted_unigrams, dict(bi_index), dict(tri_index))
    _INDEX_CACHE[cache_key] = built
    return built


def _predict_next_tokens(
    tokens: list[str],
    top_k: int,
    tables: dict[str, dict],
) -> list[tuple[str, int]]:
    sorted_unigrams, bi_index, tri_index = _get_lookup_index(tables)
    if len(tokens) >= 2:
        tri_matches = tri_index.get((tokens[-2], tokens[-1]))
        if tri_matches:
            return tri_matches[:top_k]
    if tokens:
        bi_matches = bi_index.get(tokens[-1])
        if bi_matches:
            return bi_matches[:top_k]
    return sorted_unigrams[:top_k]


def predict_next(
    word: str, top_k: int = 5, tables: dict | None = None
) -> list[tuple[str, int]]:
    """Predict the most likely next word after ``word`` (3-gram -> 2-gram -> 1-gram).

    ``word`` may be a single token (``"khi"``) or multi-word context
    (``"pasian in"``). When two or more tokens are given, trigrams matching
    ``(w[-2], w[-1])`` are preferred before backing off to bigrams matching
    ``w[-1]`` and then top unigrams.
    """
    if tables is None:
        tables = load_ngram_tables()
    unigrams = tables.get("unigrams", {})
    bigrams = tables.get("bigrams", {})
    trigrams = tables.get("trigrams", {})
    if not unigrams and not bigrams and not trigrams:
        return []
    tokens = word.lower().split()
    return _predict_next_tokens(tokens, top_k, tables)


def predict_completion(
    prefix: str, top_k: int = 5, tables: dict | None = None
) -> list[tuple[str, float]]:
    """Generate completions for ``prefix`` using 3-gram -> 2-gram -> 1-gram chaining.

    Seeds up to ``top_k`` distinct first-step next words and greedily extends
    each branch up to 20 tokens using trigram context when available, backing
    off to bigrams and unigrams.
    """
    if tables is None:
        tables = load_ngram_tables()
    unigrams = tables.get("unigrams", {})
    bigrams = tables.get("bigrams", {})
    trigrams = tables.get("trigrams", {})
    if not unigrams and not bigrams and not trigrams:
        return []
    tokens = prefix.lower().split()
    if not tokens:
        return []

    max_len = 20
    if len(tokens) >= max_len:
        return [(" ".join(tokens), 0.0)]

    first_choices = _predict_next_tokens(tokens, max(1, top_k), tables)
    if not first_choices:
        return []

    completions: list[tuple[str, float]] = []
    for next_word, first_cnt in first_choices[:top_k]:
        chain = [*tokens, next_word]
        score = float(first_cnt)
        while len(chain) < max_len:
            step = _predict_next_tokens(chain, 1, tables)
            if not step:
                break
            nxt, cnt = step[0]
            chain.append(nxt)
            score += cnt
        completions.append((" ".join(chain), score))

    return completions[:top_k]


def suggest_corrections(
    word: str, top_k: int = 3, tables: dict | None = None
) -> list[tuple[str, int]]:
    """Suggest spelling corrections for ``word`` via Levenshtein distance.

    Compares ``word`` against unigram keys that share the first two characters
    (prefix filter for speed). Returns the top_k closest matches as
    (candidate, distance). Returns an empty list if tables are empty or
    no candidates are found.
    """
    if tables is None:
        tables = load_ngram_tables()
    unigrams = tables.get("unigrams", {})
    if not unigrams:
        return []
    word = word.lower()
    prefix = word[:2] if len(word) >= 2 else word
    candidates = [w for w in unigrams if w.startswith(prefix)]
    if not candidates:
        candidates = list(unigrams.keys())
    distances = [(w, _levenshtein(word, w)) for w in candidates]
    distances.sort(key=lambda x: x[1])
    return distances[:top_k]


def _levenshtein(a: str, b: str) -> int:
    """Compute the Levenshtein distance between two strings (stdlib only)."""
    m, n = len(a), len(b)
    if m == 0:
        return n
    if n == 0:
        return m
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, n + 1):
            temp = dp[j]
            if a[i - 1] == b[j - 1]:
                dp[j] = prev
            else:
                dp[j] = 1 + min(prev, dp[j], dp[j - 1])
            prev = temp
    return dp[n]
