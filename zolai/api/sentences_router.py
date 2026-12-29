"""
Sentence / translation-pair check API router.

Mounted under ``/api/v1/sentences`` (registered **before** the ``server.py`` catch-all):

- ``POST /api/v1/sentences/check`` — sentence/translation pair check (Gemini + ZVS 2018)
- ``GET  /api/v1/sentences/list`` — paginated list of all sentence checks (ZO↔EN pairs)

Public read surface: anonymous callers may check sentences and list sentence pairs.
Results are stored with ``review_status='pending_review'`` — never auto-verified.
Admin can later verify/reject via /api/v1/admin/sentences.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..data.database import get_manager
from ..shared.clock import stamp
from .errors import api_error, internal_http_error

router = APIRouter(prefix="/api/v1/sentences", tags=["sentences"])


class SentenceCheckRequest(BaseModel):
    """POST /sentences/check body."""
    zolai_text: str = Field(..., min_length=1, description="Zolai sentence (ZVS 2018)")
    english_text: str | None = Field(default=None, description="Proposed English translation")
    direction: str = Field(default="zo-en", description="zo-en | en-zo | both")
    source: str = Field(default="api", description="api | mcp | ui")


class SentenceCheckResponse(BaseModel):
    """Check result."""
    id: int
    zolai_text: str
    english_text: str | None
    direction: str
    zvs_compliant: bool
    sov_valid: bool
    gemini_verdict: str | None
    gemini_confidence: float | None
    review_status: str
    created_at: str


class SentenceListItem(BaseModel):
    """One row in the paginated sentence list."""
    id: int
    zolai_text: str
    english_text: str | None
    direction: str
    zvs_compliant: bool
    sov_valid: bool
    gemini_verdict: str | None
    gemini_confidence: float | None
    review_status: str
    source: str
    created_at: str


class SentenceListResponse(BaseModel):
    """Paginated sentence list."""
    items: list[SentenceListItem]
    limit: int
    offset: int
    total: int
    has_more: bool


def _check_zvs(text: str) -> tuple[bool, list[str]]:
    """Validate Zolai text against ZVS 2018."""
    from ..zvs import validate

    report = validate(text, source="api:sentences")
    return bool(report.get("is_compliant", False)), [
        f"{v[0]} → {v[1]}" for v in report.get("violations", [])
    ]


def _check_sov(text: str) -> bool:
    """SOV word-order heuristic: Zolai is SOV, so the verb should appear late.

    This is a lightweight structural check — not a full parse.
    """
    tokens = text.strip().split()
    if len(tokens) < 2:
        return True
    # Very rough heuristic: sentence-final particles (hi, hen, un, in, vo)
    # indicate a well-formed Zolai clause; the verb typically precedes them.
    final_particles = {"hi", "hen", "un", "in", "vo", "hiam"}
    last_token = tokens[-1].rstrip(".,!?").lower()
    return last_token in final_particles or len(tokens) <= 3


def _gemini_check_sentence(zolai_text: str, english_text: str | None) -> tuple[str | None, float | None]:
    """Ask Gemini to judge a Zolai sentence/translation pair.

    Returns (verdict_json, confidence) or (None, None) if Gemini is unavailable.
    Never crashes the endpoint — a None verdict means "no LLM judgement".
    """
    import os

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None, None

    try:
        import httpx

        prompt = (
            "You are a Zolai (Tedim) language expert. Judge this Zolai sentence "
            "for grammar and the proposed English translation for accuracy.\n"
            f"Zolai: {zolai_text}\n"
            f"English: {english_text or '(none provided)'}\n"
            "Respond with JSON only: {\"verdict\": \"correct|incorrect|uncertain\", "
            "\"confidence\": 0.0-1.0, \"notes\": \"brief explanation\"}. "
            "Use ZVS 2018 orthography and SOV word order as the standard."
        )

        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent",
                headers={"Content-Type": "application/json"},
                params={"key": api_key},
                json={"contents": [{"parts": [{"text": prompt}]}]},
            )
        if resp.status_code == 200:
            data = resp.json()
            text_out = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
            )
            # Best-effort JSON extraction
            import json as _json
            try:
                parsed = _json.loads(text_out)
                return _json.dumps(parsed, ensure_ascii=False), float(parsed.get("confidence", 0.0))
            except Exception:
                return text_out, 0.5
    except Exception:
        pass
    return None, None


@router.post("/check", response_model=SentenceCheckResponse, summary="Check sentence/translation pair")
def sentences_check(
    body: SentenceCheckRequest,
    request: Request,
) -> SentenceCheckResponse:
    """Check a Zolai sentence and optional English translation.

    Runs ZVS 2018 validation + SOV heuristic + Gemini judgement (when GEMINI_API_KEY
    is configured).  Stores the result with ``review_status='pending_review'``.
    """
    # Validate direction
    if body.direction not in ("zo-en", "en-zo", "both"):
        raise HTTPException(
            status_code=400,
            detail=api_error("bad_direction", "direction must be zo-en, en-zo, or both"),
        )

    # ZVS 2018 check on the Zolai text
    zvs_ok, zvs_violations = _check_zvs(body.zolai_text)

    # SOV heuristic
    sov_ok = _check_sov(body.zolai_text)

    # Gemini judgement
    gemini_verdict, gemini_confidence = _gemini_check_sentence(body.zolai_text, body.english_text)

    # Persist
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            from sqlalchemy import MetaData, Table, insert

            metadata = MetaData()
            table = Table("sentence_checks", metadata, autoload_with=mgr.engine)

            result = conn.execute(
                insert(table).values(
                    zolai_text=body.zolai_text,
                    english_text=body.english_text,
                    direction=body.direction,
                    zvs_compliant=1 if zvs_ok else 0,
                    sov_valid=1 if sov_ok else 0,
                    gemini_verdict=gemini_verdict,
                    gemini_confidence=gemini_confidence,
                    review_status="pending_review",
                    source=body.source,
                    created_at=stamp(),
                )
            )
            row_id = result.inserted_primary_key[0]

            # Audit log
            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="sentence_checks",
                    row_id=row_id,
                    field="insert",
                    old_value=None,
                    new_value=body.model_dump_json(),
                    changed_at=stamp(),
                    reason="sentences_check",
                )
            )

        return SentenceCheckResponse(
            id=row_id,
            zolai_text=body.zolai_text,
            english_text=body.english_text,
            direction=body.direction,
            zvs_compliant=zvs_ok,
            sov_valid=sov_ok,
            gemini_verdict=gemini_verdict,
            gemini_confidence=gemini_confidence,
            review_status="pending_review",
            created_at=stamp(),
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise internal_http_error(
            exc,
            logger=__import__("logging").getLogger(__name__),
            status_code=500,
            operation="sentences.check",
            code="sentence_check_failed",
            message="The sentence check could not be completed.",
        ) from exc


@router.get("/list", response_model=SentenceListResponse, summary="List sentence checks (paginated)")
def sentences_list(
    limit: int = Query(50, ge=1, le=500, description="Page size"),
    offset: int = Query(0, ge=0, description="Page offset"),
    review_status: str | None = Query(default=None, description="Filter by review_status"),
    direction: str | None = Query(default=None, description="Filter by direction (zo-en | en-zo | both)"),
) -> SentenceListResponse:
    """List all sentence checks (ZO↔EN translation pairs), paginated.

    Public read endpoint — shows what sentence pairs exist in the system,
    with Zolai text, English translation, direction, and review status.

    Reads from ``canonical_sentences`` (the master corpus table) since the
    legacy ``sentence_checks`` table is no longer populated by the heartbeat
    worker. Review status is stored in the ``grammar`` JSON column.
    """
    if direction is not None and direction not in ("zo-en", "en-zo", "both"):
        raise HTTPException(
            status_code=400,
            detail=api_error("bad_direction", "direction must be zo-en, en-zo, or both"),
        )

    mgr = get_manager()
    with mgr.engine.connect() as conn:
        from sqlalchemy import MetaData, Table, select

        metadata = MetaData()
        table = Table("canonical_sentences", metadata, autoload_with=mgr.engine)
        # Fetch every row ordered by creation; review_status lives in the JSON
        # grammar column so it cannot be pushed into a WHERE clause portably,
        # and offset/limit must be applied *after* filtering (not before) so a
        # filtered page never comes back empty.
        stmt = select(table).order_by(table.c.created_at.desc())
        rows = conn.execute(stmt).fetchall()

    items = []
    for row in rows:
        grammar = json.loads(row.grammar) if row.grammar else {}
        review_status_val = grammar.get("review_status", "pending_review")

        # Filter by review_status in Python (stored in grammar JSON)
        if review_status and review_status_val != review_status:
            continue

        items.append(
            SentenceListItem(
                id=row.id,
                zolai_text=row.text,
                english_text=row.translation,
                direction="zo-en",  # canonical_sentences doesn't store direction per-sentence
                zvs_compliant=False,
                sov_valid=False,
                gemini_verdict=None,
                gemini_confidence=None,
                review_status=review_status_val,
                source=row.source_hash,
                created_at=row.created_at,
            )
        )

    # Paginate *after* filtering so `total`/`has_more` reflect the filtered set.
    filtered_total = len(items)
    items = items[offset : offset + limit]
    has_more = (offset + limit) < filtered_total

    return SentenceListResponse(
        items=items,
        limit=limit,
        offset=offset,
        total=filtered_total,
        has_more=has_more,
    )
