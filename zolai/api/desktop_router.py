"""Desktop Router — handles all 14 tool categories for the Zolai Desktop UI.
Routes desktop UI calls to the appropriate zolai-core functions and scripts."""
import json
import logging
import subprocess
import sys

from fastapi import APIRouter, Depends, Query

from ..config import config
from ..data.repositories import get_repository
from .auth import require_scope
from .errors import internal_error_envelope

# /desktop/* exposes corpus internals (table names, row counts, DB size) and can
# shell out to scripts, so it is a guarded surface. In the default `warn` auth
# mode this still dual-accepts unauthenticated calls (logged, rate-limited); if
# ZOLAI_API_AUTH is flipped to `enforce` it starts requiring a `dataset:read`
# key automatically, with no code change here.
logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/desktop",
    tags=["desktop"],
    dependencies=[Depends(require_scope("dataset:read"))],
)

SCRIPTS_DIR = config.paths.datasets_scripts
ZOLAI_CORE = str(config.paths.root)

# Scripts are grouped under zolai-datasets/scripts/<category>/. Try the
# category folders in this order after a direct lookup.
SCRIPT_SUBDIRS = ("my", "bible", "training", "gemini", "annotation", "online", "zvs")

def resolve_script(name: str):
    """Locate a script under SCRIPTS_DIR, checking the root then category folders."""
    direct = SCRIPTS_DIR / name
    if direct.exists():
        return direct
    for sub in SCRIPT_SUBDIRS:
        candidate = SCRIPTS_DIR / sub / name
        if candidate.exists():
            return candidate
    return None

def run_script(name: str, *args: str, timeout: int = 120):
    """Run a zolai script and return parsed JSON output."""
    script = resolve_script(name)
    if not script:
        return {"error": f"Script not found: {name}"}
    try:
        r = subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True, text=True, timeout=timeout,
            cwd=ZOLAI_CORE
        )
        if r.returncode != 0:
            logger.error(
                "desktop.run_script: %s exited with status %s:\n%s",
                name, r.returncode, r.stderr,
            )
            return {"error": f"The {name} script failed. Check the server log for details."}
        try:
            return json.loads(r.stdout) if r.stdout.strip() else {"success": True}
        except json.JSONDecodeError:
            return {"output": r.stdout[:2000]}
    except subprocess.TimeoutExpired:
        return {"error": "Script timed out"}
    except Exception as e:
        # The desktop UI reads {"error": <text>}; keep that exact shape and
        # swap only the message value. The raw exception + traceback go to the
        # log via internal_error_envelope (zolai/api/errors.py).
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.run_script",
            code="script_failed",
            message=f"The {name} script could not be run. Check the server log for details.",
            script=name,
        )
        return {"error": detail["message"]}

def get_db():
    """Get a connection to the canonical DB via the generic data layer."""
    from ..data import db

    db_path = config.paths.zolai_db
    return db.connect(db_path, timeout=5)

def serialize_row(row):
    """Serialize a database row."""
    return [str(c) if c is not None else "" for c in row]

def _desktop_repo():
    """Desktop workbench repository; ``get_db`` stays the single connection seam
    (error-envelope tests and the offload probe patch it)."""
    return get_repository("desktop", connector=get_db)


# ═══════════════════════════════════════════
# DATABASE TOOLS
# ═══════════════════════════════════════════

@router.get("/tables")
def db_tables():
    """List all database tables with row counts."""
    try:
        counts = _desktop_repo().table_counts()
        result = [{"table": t, "rows": c} for t, c in counts.items()]
        return {"tables": result, "total": len(result)}
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.db_tables",
            code="table_list_unavailable",
            message='The table list could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}


@router.get("/query")
def db_query(sql: str = Query(...)):
    """Run a SQL query (SELECT only) through the desktop repository."""
    try:
        data = _desktop_repo().select_query(sql)
        return {
            "columns": data["columns"],
            "rows": [serialize_row(r) for r in data["rows"]],
            "count": data["count"],
        }
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.db_query",
            code="query_failed",
            message='The query could not be run. Check the query and try again; details are in the server log.',
        )
        return {"error": detail["message"]}


@router.get("/stats")
def db_stats():
    """Get database statistics (dashboard shape)."""
    try:
        repo = _desktop_repo()
        counts = repo.table_counts()
        total = sum(counts.values())
        dict_total, my_count = repo.dictionary_coverage()
        pct = round(my_count / dict_total * 100, 1) if dict_total else 0.0
        size_bytes = repo.database_size_bytes() or 0
        return {
            "total_tables": len(counts),
            "total_rows": total,
            "database_size_mb": round(size_bytes / 1024 / 1024, 1),
            "dictionary": {"total": counts.get("dictionary", 0), "coverage_myanmar_pct": pct},
            "bible": {"total_verses": counts.get("bible_verses", 0)},
            "training": {
                "translation_pairs": counts.get("translations", 0),
                "training_exercises": counts.get("training_exercises", 0),
                "vocabulary_entries": counts.get("vocab", 0),
                "phrases": counts.get("phrases", 0),
                "grammar_patterns": counts.get("grammar_patterns", 0),
                "proverbs": counts.get("proverbs", 0),
                "word_alignments": counts.get("word_alignments", 0),
                "word_usage_profiles": counts.get("word_usage", 0),
            },
            "provenance": {"audit_log_entries": counts.get("data_audit_log", 0)},
            "table_details": counts,
        }
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.db_stats",
            code="stats_unavailable",
            message='Database statistics could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}


@router.get("/table-data")
def table_data(
    table: str = Query(...),
    page: int = Query(1),
    page_size: int = Query(25),
    sort_by: str = Query(None),
    sort_dir: str = Query("asc"),
):
    """Get paginated rows from any table with optional sorting."""
    try:
        return _desktop_repo().table_page(
            table, page=page, page_size=page_size, sort_by=sort_by, sort_dir=sort_dir
        )
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.table_data",
            code="table_rows_unavailable",
            message='The table rows could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}


@router.get("/table-schema")
def table_schema(table: str = Query(...)):
    """Get column schema for a table (live schema via the desktop repository)."""
    try:
        return _desktop_repo().table_schema(table)
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.table_schema",
            code="table_schema_unavailable",
            message='The table schema could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}

# ═══════════════════════════════════════════
# DICTIONARY TOOLS
# ═══════════════════════════════════════════


@router.get("/dict/browse")
def dict_browse(limit: int = 50, offset: int = 0, q: str = None, clean: bool = False):
    """Browse dictionary entries with pagination, optional letter filter, and clean filter."""
    try:
        return _desktop_repo().browse_dictionary(limit=limit, offset=offset, q=q, clean=clean)
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.dict_browse",
            code="dictionary_unavailable",
            message='Dictionary entries could not be loaded. Retry in a few seconds.',
        )
        return {"error": detail["message"]}


@ router.get("/dict/stats")
def dict_stats():
    """Get dictionary statistics."""
    try:
        return _desktop_repo().dictionary_stats()
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.dict_stats",
            code="dictionary_stats_unavailable",
            message='Dictionary statistics could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}

@ router.get("/dict/non-zolai")
def dict_non_zolai():
    """Check for non-Zolai words."""
    return run_script("check_non_zolai.py", "--quiet")


# ═══════════════════════════════════════════
# BIBLE TOOLS
# ═══════════════════════════════════════════

@ router.get("/bible/study")
def bible_study(book: str = Query(...)):
    """Study a Bible book."""
    return run_script("bible_engine.py", "--study", "--book", book)

@ router.get("/bible/learn")
def bible_learn(level: str = Query(...)):
    """Progressive learning exercise."""
    return run_script("bible_engine.py", "--learn", "--level", level)

@ router.get("/bible/context/book")
def bible_context_book(book: str = Query(...)):
    """Per-book context analysis."""
    return run_script("context_deep_learner.py", "--book", book)

@ router.get("/bible/context/word")
def bible_context_word(word: str = Query(...)):
    """Word usage profile."""
    return run_script("context_deep_learner.py", "--word", word)

@ router.get("/bible/context/topics")
def bible_context_topics():
    """List topic clusters."""
    return run_script("context_deep_learner.py", "--topics")


# ═══════════════════════════════════════════
# BIBLE NAVIGATION ENDPOINTS
# ═══════════════════════════════════════════




@router.get("/bible/books")
def bible_books():
    """List all Bible books with verse counts in canonical order."""
    try:
        books = _desktop_repo().bible_books()
        return {"books": books, "total": len(books)}
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.bible_books",
            code="book_list_unavailable",
            message='The Bible book list could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}


@router.get("/bible/chapters")
def bible_chapters(book: str = Query(...)):
    """List chapters for a Bible book with verse counts."""
    try:
        chapters = _desktop_repo().bible_chapters(book)
        return {"book": book, "chapters": chapters, "total": len(chapters)}
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.bible_chapters",
            code="chapter_list_unavailable",
            message='The chapter list could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}


@router.get("/bible/verses")
def bible_verses(
    book: str = Query(...),
    chapter: int = Query(...),
    verse_start: int = Query(None),
    verse_end: int = Query(None),
    versions: str = Query("tdb77,tedim2010,kjv"),
):
    """Get all verses for a Bible chapter with parallel translations.

    Optional verse_start/verse_end filter a range of verses within the chapter.
    """
    try:
        verses = _desktop_repo().bible_verses(book, chapter, verse_start, verse_end)
        return {
            "book": book,
            "chapter": chapter,
            "book_name": verses[0]["book_name"] if verses else book,
            "verses": verses,
            "total": len(verses),
        }
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.bible_verses",
            code="verses_unavailable",
            message='The verses could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}

# ═══════════════════════════════════════════
# GEMINI TOOLS
# ═══════════════════════════════════════════

@ router.get("/gemini/fill-en")
def gemini_fill_en(limit: int = Query(50)):
    """Fill missing English translations."""
    return run_script("gemini_translate.py", "--fill-en", "--limit", str(limit))

@ router.get("/gemini/fill-my")
def gemini_fill_my(limit: int = Query(50)):
    """Fill missing Myanmar translations."""
    return run_script("gemini_translate.py", "--fill-my", "--limit", str(limit))


@router.get("/gemini/coverage")
def gemini_coverage():
    """Check translation coverage from database."""
    try:
        return _desktop_repo().coverage_stats()
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.gemini_coverage",
            code="coverage_unavailable",
            message='Translation coverage could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}

@ router.get("/gemini/fill")
def gemini_fill(text: str = Query(...), lang: str = Query("my")):
    """Quick Gemini fill for a word."""
    return run_script("gemini_translate.py", "--fill", "--text", text, "--lang", lang)


# ═══════════════════════════════════════════
# TRAINING TOOLS
# ═══════════════════════════════════════════

@ router.get("/training/generate")
def training_generate(type: str = Query(...), count: int = Query(1000)):
    """Generate training data."""
    return run_script("generate_training_data.py", "--type", type, "--count", str(count))

@ router.get("/training/generate-sentences")
def training_sentences():
    """Generate Bible-template sentences."""
    return run_script("generate_sentences.py")

@ router.get("/training/validate")
def training_validate(text: str = Query(...)):
    """Validate sentences."""
    return run_script("validate_sentences.py", "--text", text)

@ router.get("/training/deep-validate")
def training_deep_validate(text: str = Query(...)):
    """Deep validate sentences."""
    return run_script("deep_validate.py", "--text", text)

@ router.get("/training/build")
def training_build():
    """Build training dataset."""
    return run_script("build_training_corpus.py")

@ router.get("/training/build-qwen")
def training_build_qwen():
    """Build Qwen3 format."""
    return run_script("format_training_data.py")

@ router.get("/training/export")
def training_export(fmt: str = Query("jsonl")):
    """Export training data."""
    return run_script("build_training_corpus.py", "--export", fmt)

@ router.get("/training/build-corpus")
def training_corpus_build():
    """Build corpus."""
    return run_script("build_training_corpus.py", "--full")

@ router.get("/training/corpus-stats")
def training_corpus_stats():
    """Get corpus statistics."""
    return run_script("build_training_corpus.py", "--stats")


# ═══════════════════════════════════════════
# TEST & QUIZ TOOLS
# ═══════════════════════════════════════════

@ router.get("/test/quiz")
def test_quiz(level: str = Query("A1"), qtype: str = Query("all")):
    """Proficiency quiz."""
    return run_script("proficiency_test.py", "--level", level, "--type", qtype)

@ router.get("/test/stats")
def test_stats():
    """Test statistics."""
    return run_script("proficiency_test.py", "--stats")


# ═══════════════════════════════════════════
# GRAMMAR TOOLS
# ═══════════════════════════════════════════

@ router.get("/grammar/check")
def grammar_check(text: str = Query(...)):
    """Check grammar."""
    return run_script("grammar_check.py", "--text", text)

@ router.get("/grammar/negation-rules")
def grammar_negation():
    """Get negation rules reference."""
    return run_script("grammar_check.py", "--negation-rules")


# ═══════════════════════════════════════════
# PARAGRAPH TOOLS
# ═══════════════════════════════════════════

@ router.get("/paragraph/analyze")
def paragraph_analyze(text: str = Query(...)):
    """Analyze paragraph."""
    return run_script("paragraph_engine.py", "--analyze", "--text", text)

@ router.get("/paragraph/style")
def paragraph_style(text: str = Query(...), style: str = Query("FORMAL")):
    """Style transfer."""
    return run_script("paragraph_engine.py", "--style", style, "--text", text)

@ router.get("/paragraph/paraphrase")
def paragraph_paraphrase(text: str = Query(...), level: str = Query("Minimal")):
    """Paraphrase text."""
    return run_script("paragraph_engine.py", "--paraphrase", "--level", level, "--text", text)


# ═══════════════════════════════════════════
# ZVS TOOLS
# ═══════════════════════════════════════════

@ router.get("/zvs/validate")
def zvs_validate(text: str = Query(...)):
    """Validate ZVS 2018 compliance."""
    return run_script("zolai-zvs", "validate", text)

@ router.get("/zvs/forbidden")
def zvs_forbidden():
    """List forbidden forms."""
    return run_script("zolai-zvs", "forbidden")


# ═══════════════════════════════════════════
# PATTERN TOOLS
# ═══════════════════════════════════════════


@ router.get("/pattern/stats")
def pattern_stats():
    """Get grammar pattern statistics from grammar_patterns table."""
    try:
        total, by_function = _desktop_repo().pattern_stats()
        output = json.dumps({"total": total, "by_function": by_function}, indent=2)
        return {"output": output}
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.pattern_stats",
            code="pattern_stats_unavailable",
            message='Grammar pattern statistics could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}


@ router.get("/pattern/learn")
def pattern_learn(limit: int = Query(20)):
    """Get sample grammar patterns from grammar_patterns table."""
    try:
        rows = _desktop_repo().pattern_samples(limit)
        output = json.dumps(rows, indent=2, ensure_ascii=False)
        return {"output": output}
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.pattern_learn",
            code="patterns_unavailable",
            message='Sample grammar patterns could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}

# ═══════════════════════════════════════════
# EXPORT TOOLS
# ═══════════════════════════════════════════


@ router.get("/export/{data_type}")
def export_data(data_type: str, limit: int = Query(20)):
    """Export data to JSONL format — returns count + sample as formatted JSON string."""
    table_map = {
        "dictionary": "dictionary",
        "bible": "bible_verses",
        "vocabulary": "vocabulary",
        "grammar": "grammar_patterns",
        "phrases": "phrases",
        "exercises": "training_exercises",
    }
    table = table_map.get(data_type)
    if not table:
        return {"error": f"Must be one of: {', '.join(table_map.keys())}"}

    try:
        total, sample = _desktop_repo().export_sample(table, limit)
        output = json.dumps({"table": table, "total": total, "sample": sample}, indent=2, ensure_ascii=False)
        return {"output": output}
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.export_data",
            code="export_failed",
            message='The export could not be prepared. Retry in a few seconds.',
        )
        return {"error": detail["message"]}

# ═══════════════════════════════════════════
# AUDIT TOOLS
# ═══════════════════════════════════════════


@ router.get("/audit/recent")
def audit_recent(limit: int = Query(50)):
    """Get recent audit log entries from data_audit_log table."""
    try:
        rows = _desktop_repo().audit_recent(limit)
        return {"results": rows}
    except Exception as e:
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.audit_recent",
            code="audit_unavailable",
            message='Recent audit entries could not be read. Retry in a few seconds.',
        )
        return {"error": detail["message"]}

# ═══════════════════════════════════════════
# AI MODELS ENDPOINT
# ═══════════════════════════════════════════


# ═══════════════════════════════════════════
# AI MODELS ENDPOINT (Dynamic)
# ═══════════════════════════════════════════

@router.get("/ai/models")
def get_ai_models():
    """Get available AI models from zolai-core configuration."""
    try:
        # Try to get Gemini models from environment or config
        gemini_models = [
            "gemini-3-flash",
            "gemini-3-pro-plus",
            "gemini-3-pro",
            "gemini-3-flash-thinking",
            "gemini-3-flash-plus",
            "gemini-3-flash-thinking-plus",
            "gemini-3-pro-advanced",
            "gemini-3-flash-advanced",
            "gemini-3-flash-thinking-advanced",
        ]

        # OpenRouter free models
        openrouter_models = [
            "mimo-v2.5-free",
            "nemotron-3-ultra-free",
            "hy3-free",
            "muse-spark-1.2-contributor-free",
        ]

        # Local Zolai model
        local_models = [
            {"name": "zolai-local", "provider": "zolai", "type": "local", "endpoint": "/chat/zolai"},
        ]

        models = []
        for m in gemini_models:
            models.append({"name": m, "provider": "gemini", "type": "cloud"})
        for m in openrouter_models:
            models.append({"name": m, "provider": "openrouter", "type": "cloud"})
        for m in local_models:
            models.append(m)

        # Try to load from config if available
        try:
            from ..config import config
            # Check if config has model overrides
            if hasattr(config, 'ai_models'):
                pass
        except:
            pass

        return {"models": models, "default": "zolai-local"}
    except Exception as e:
        # The desktop UI reads {"error": <text>}; keep that exact shape and
        # swap only the message value. The raw exception + traceback go to the
        # log via internal_error_envelope (zolai/api/errors.py).
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.get_ai_models",
            code="model_list_unavailable",
            message='The model list could not be built. The default local model is still available.',
        )
        return {"models": [{"name": "zolai-local", "provider": "zolai", "type": "local", "endpoint": "/chat/zolai"}], "default": "zolai-local", "error": detail["message"]}


# ═══════════════════════════════════════════
# OLLAMA MODELS ENDPOINT (Dynamic)
# ═══════════════════════════════════════════

@router.get("/ollama/models")
async def get_ollama_models():
    """Get available Ollama models from local Ollama server."""
    try:
        import httpx
        # Default Ollama URL from config
        ollama_url = getattr(config, 'ollama_url', 'http://localhost:11434')

        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{ollama_url}/api/tags")
            if response.status_code == 200:
                data = response.json()
                models = []
                for m in data.get("models", []):
                    models.append({
                        "name": m.get("name", ""),
                        "provider": "ollama",
                        "type": "local",
                        "size": m.get("size", 0),
                        "digest": m.get("digest", ""),
                        "endpoint": "/chat/zolai"
                    })
                return {"models": models, "default": "zolai-local"}
            else:
                return {"models": [], "default": "zolai-local", "error": f"Ollama returned {response.status_code}"}
    except Exception as e:
        # The desktop UI reads {"error": <text>}; keep that exact shape and
        # swap only the message value. The raw exception + traceback go to the
        # log via internal_error_envelope (zolai/api/errors.py).
        detail = internal_error_envelope(
            e,
            logger=logger,
            operation="desktop.get_ollama_models",
            code="ollama_unavailable",
            message='Local models could not be listed. Make sure the Ollama server is running and try again.',
        )
        return {"models": [], "default": "zolai-local", "error": detail["message"]}
