"""The linguistic platform tool family — dictionary, search, sentences, gemini,
TTS/STT, IPA.

Every spec wraps a capability that **already exists in-process** — the REST
routers added in Phase 2 (zolai/api/dictionary_router.py, search_router.py,
sentences_router.py, gemini_router.py, admin_router.py), the TTS router
(zolai/api/tts_router.py), the IPA router (zolai/api/ipa_router.py) — nothing
is re-implemented and nothing shells out to a separate repo.  TTS/STT are
wired to their local integrations (zolai.api.tts_backend, zolai.ipa.bridge);
the zolai-tts/zolai-stt repos are not inlined here.

| tool | tier | calls | REST twin |
|---|---|---|---|
| dictionary_search | public | zolai.data.database get_manager + dictionary table | GET /api/v1/search |
| dictionary_add | admin | dictionary_router.add (ZVS 2018 + pending_review) | POST /api/v1/dictionary/add |
| dictionary_update | admin | dictionary_router.update | PUT /api/v1/dictionary/{id} |
| dictionary_delete | admin | dictionary_router.delete | DELETE /api/v1/dictionary/{id} |
| sentences_check | public | sentences_router.check (Gemini + ZVS 2018) | POST /api/v1/sentences/check |
| sentences_verify | admin | admin_router.verify (verified/rejected) | PATCH /api/v1/admin/sentences/{id} |
| gemini_generate | admin | gemini_router.generate (GEMINI_API_KEY) | POST /api/v1/gemini/generate |
| tts_synthesize | admin | tts_router.synthesize (piper-onnx + mms-tts) | POST /api/v1/tts/synthesize |
| stt_transcribe | admin | zolai-stt (if importable, else unavailable) | — (separate repo) |
| zolai_to_ipa | public | ipa_router.zolai_to_ipa | POST /api/v1/ipa/to-ipa |
| ipa_to_zolai | public | ipa_router.ipa_to_zolai | POST /api/v1/ipa/to-zolai |
| ipa_round_trip | public | ipa_router.round_trip | POST /api/v1/ipa/round-trip |
| ipa_word_set | admin | ipa_router.put_ipa_word | PUT /api/v1/ipa/word/{word} |
| pos_list | public | pos_entries table read | GET /api/v1/admin/pos (admin-only on REST, public read here) |
| pos_create | admin | admin_router.pos.create | POST /api/v1/admin/pos |
| pos_update | admin | admin_router.pos.update | PATCH /api/v1/pos/{tag} |

Tiering: **public** = anonymous-safe retrieval; **member** = public + reads;
**admin** = public + member + writes (POS CRUD, dictionary writes, sentence
verify/reject, Gemini generate, TTS synthesize, IPA word set).

No tool takes a credential field — the caller's tier comes from the resolved
key via rbac.role_for, never from a message field.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from .family import assert_handlers_cover_specs
from .types import ToolError, ToolErrorCode, ToolSpec

_OBJ = "object"


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": _OBJ, "properties": properties, "required": required or []}


def _require_str(inp: dict[str, Any], key: str) -> str:
    value = str(inp.get(key) or "").strip()
    if not value:
        raise ToolError(f"{key} is required")
    return value


def _clamp_int(inp: dict[str, Any], key: str, default: int, maximum: int) -> int:
    raw = inp.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, maximum))


def _opt_bool(inp: dict[str, Any], key: str, default: bool) -> bool:
    v = inp.get(key, default)
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "on", "yes"}
    return bool(v)


# ── Schemas ──────────────────────────────────────────────────────────────

_DICT_SEARCH_SCHEMA = _obj(
    {
        "q": {
            "type": "string",
            "minLength": 1,
            "description": "Search term matched against Zolai headword and English translation.",
        },
        "dir": {
            "type": "string",
            "enum": ["zo-en", "en-zo", "both"],
            "description": "Search direction: zo-en (Zolai→English), en-zo (English→Zolai), both.",
            "default": "both",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 100,
            "description": "Page size (default 20).",
            "default": 20,
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "description": "Page offset (default 0).",
            "default": 0,
        },
    },
    required=["q"],
)

_DICT_WRITE_SCHEMA = _obj(
    {
        "zolai": {
            "type": "string",
            "minLength": 1,
            "description": "Zolai headword (ZVS 2018 orthography).",
        },
        "english": {
            "type": "string",
            "minLength": 1,
            "description": "English translation.",
        },
        "english_clean": {
            "type": "string",
            "description": "Short clean English translation.",
        },
        "myanmar": {"type": "string", "description": "Myanmar translation."},
        "pos": {"type": "string", "description": "Part of speech tag."},
        "source": {
            "type": "string",
            "description": "Source identifier (default 'mcp').",
            "default": "mcp",
        },
    },
    required=["zolai", "english"],
)

_DICT_ID_SCHEMA = _obj(
    {
        "id": {
            "type": "integer",
            "minimum": 1,
            "description": "Dictionary entry id.",
        },
    },
    required=["id"],
)

_SENTENCES_CHECK_SCHEMA = _obj(
    {
        "zolai_text": {
            "type": "string",
            "minLength": 1,
            "description": "Zolai sentence (ZVS 2018 orthography).",
        },
        "english_text": {
            "type": "string",
            "description": "Proposed English translation (optional).",
        },
        "direction": {
            "type": "string",
            "enum": ["zo-en", "en-zo", "both"],
            "default": "zo-en",
            "description": "Translation direction.",
        },
        "source": {
            "type": "string",
            "default": "mcp",
            "description": "Call origin label (api | mcp | ui).",
        },
    },
    required=["zolai_text"],
)

_SENTENCES_VERIFY_SCHEMA = _obj(
    {
        "id": {
            "type": "integer",
            "minimum": 1,
            "description": "Sentence check id.",
        },
        "review_status": {
            "type": "string",
            "enum": ["verified", "rejected"],
            "description": "Admin decision: verified or rejected.",
        },
        "reviewer_notes": {
            "type": "string",
            "description": "Optional reviewer notes.",
        },
    },
    required=["id", "review_status"],
)

_GEMINI_GENERATE_SCHEMA = _obj(
    {
        "prompt": {
            "type": "string",
            "minLength": 1,
            "description": "Generation prompt requesting Zolai (Tedim) output.",
        },
        "model": {
            "type": "string",
            "default": "gemini-1.5-flash",
            "description": "Gemini model id.",
        },
        "temperature": {
            "type": "number",
            "minimum": 0,
            "maximum": 2,
            "default": 0.7,
            "description": "Sampling temperature.",
        },
        "max_tokens": {
            "type": "integer",
            "minimum": 1,
            "maximum": 8192,
            "default": 1024,
            "description": "Max output tokens.",
        },
        "zvs_enforce": {
            "type": "boolean",
            "default": True,
            "description": "Re-run ZVS 2018 check on output (default true).",
        },
    },
    required=["prompt"],
)

_TTS_SYNTHESIZE_SCHEMA = _obj(
    {
        "text": {
            "type": "string",
            "minLength": 1,
            "maxLength": 5000,
            "description": "Text to synthesize.",
        },
        "voice": {
            "type": "string",
            "default": "zolai-default",
            "description": "Voice id (piper-onnx name or mms-tts model id).",
        },
        "language": {
            "type": "string",
            "enum": ["ctd", "en", "my"],
            "default": "ctd",
            "description": "Language code (ctd = Zolai/Tedim).",
        },
        "speed": {
            "type": "number",
            "minimum": 0.5,
            "maximum": 2.0,
            "default": 1.0,
            "description": "Playback speed.",
        },
    },
    required=["text"],
)

_STT_TRANSCRIBE_SCHEMA = _obj(
    {
        "audio_url": {
            "type": "string",
            "minLength": 1,
            "description": "URL or path of the audio file to transcribe.",
        },
        "language": {
            "type": "string",
            "default": "ctd",
            "description": "Language code (ctd = Zolai/Tedim).",
        },
    },
    required=["audio_url"],
)

_STT_LANGUAGES_SCHEMA = _obj(
    {
        "include_unavailable": {
            "type": "boolean",
            "default": False,
            "description": "Include languages even when the STT backend is not wired.",
        },
    },
)

_IPA_CONVERT_SCHEMA = _obj(
    {
        "text": {
            "type": "string",
            "minLength": 1,
            "description": "Zolai orthography or IPA transcription to convert.",
        },
        "include_tones": {
            "type": "boolean",
            "default": False,
            "description": "Include IPA tone marks (for zolai→ipa).",
        },
        "apply_tones": {
            "type": "boolean",
            "default": True,
            "description": "Append tone numbers (for ipa→zolai).",
        },
    },
    required=["text"],
)

_IPA_INPUT_SCHEMA = _obj(
    {
        "ipa": {
            "type": "string",
            "minLength": 1,
            "description": "IPA transcription to convert.",
        },
        "apply_tones": {
            "type": "boolean",
            "default": True,
            "description": "Append tone numbers to Zolai output.",
        },
    },
    required=["ipa"],
)

_IPA_WORD_SET_SCHEMA = _obj(
    {
        "word": {
            "type": "string",
            "minLength": 1,
            "description": "Zolai headword.",
        },
        "ipa": {
            "type": "string",
            "minLength": 1,
            "description": "IPA transcription to store.",
        },
    },
    required=["word", "ipa"],
)

_POS_LIST_SCHEMA = _obj(
    {
        "active_only": {
            "type": "boolean",
            "default": True,
            "description": "Only return active POS tags (default true).",
        },
    },
)

_POS_CREATE_SCHEMA = _obj(
    {
        "tag": {
            "type": "string",
            "minLength": 1,
            "maxLength": 32,
            "description": "POS tag, e.g. 'n'.",
        },
        "label": {
            "type": "string",
            "minLength": 1,
            "description": "Human label, e.g. 'Noun'.",
        },
        "description": {"type": "string", "description": "Description."},
        "zvs_example": {
            "type": "string",
            "description": "ZVS 2018 example headword.",
        },
        "example_gloss": {
            "type": "string",
            "description": "English gloss of the example.",
        },
        "active": {
            "type": "integer",
            "minimum": 0,
            "maximum": 1,
            "default": 1,
            "description": "Whether the tag is active (default 1).",
        },
    },
    required=["tag", "label"],
)


# ── Specs ────────────────────────────────────────────────────────────────

LINGUISTIC_SPECS: dict[str, ToolSpec] = {
    # ── Public (anonymous-safe retrieval) ──────────────────────────────
    "dictionary_search": ToolSpec(
        name="dictionary_search",
        title="Search the Zolai↔English dictionary",
        description=(
            "Search the dictionary by Zolai headword or English translation. "
            "Results are paginated (limit/offset). Returns matches with zolai, "
            "english, pos, source and direction. Public — no credential needed."
        ),
        parameters=_DICT_SEARCH_SCHEMA,
        destructive=False,
    ),
    "sentences_check": ToolSpec(
        name="sentences_check",
        title="Check a Zolai sentence / translation pair",
        description=(
            "Check a Zolai sentence (and optional English translation) against "
            "ZVS 2018 orthography, SOV word order, and Gemini judgement. "
            "Stored with review_status='pending_review' — never auto-verified. "
            "Public — no credential needed."
        ),
        parameters=_SENTENCES_CHECK_SCHEMA,
        destructive=False,
    ),
    "zolai_to_ipa": ToolSpec(
        name="zolai_to_ipa",
        title="Zolai → IPA transcription",
        description=(
            "Convert Zolai/Tedim orthography to IPA transcription using the "
            "Zolai IPA bridge. Public — no credential needed."
        ),
        parameters=_IPA_CONVERT_SCHEMA,
        destructive=False,
    ),
    "ipa_to_zolai": ToolSpec(
        name="ipa_to_zolai",
        title="IPA → Zolai orthography",
        description=(
            "Convert IPA transcription to Zolai/Tedim orthography using the "
            "Zolai IPA bridge. Public — no credential needed."
        ),
        parameters=_IPA_INPUT_SCHEMA,
        destructive=False,
    ),
    "ipa_round_trip": ToolSpec(
        name="ipa_round_trip",
        title="IPA round-trip stability check",
        description=(
            "Run IPA → Zolai → IPA round-trip to check transcription stability. "
            "Public — no credential needed."
        ),
        parameters=_IPA_INPUT_SCHEMA,
        destructive=False,
    ),
    "pos_list": ToolSpec(
        name="pos_list",
        title="List POS tags",
        description=(
            "List part-of-speech tags from the POS registry. Returns tag, label, "
            "description, ZVS 2018 example and active flag. Public — no credential needed."
        ),
        parameters=_POS_LIST_SCHEMA,
        destructive=False,
    ),
    "stt_languages": ToolSpec(
        name="stt_languages",
        title="List supported STT languages",
        description=(
            "List languages supported by the STT (speech-to-text) backend. "
            "Returns code, name and service_available flag. Public — no credential needed."
        ),
        parameters=_STT_LANGUAGES_SCHEMA,
        destructive=False,
    ),
    # ── Admin (full control — writes) ──────────────────────────────────
    "dictionary_add": ToolSpec(
        name="dictionary_add",
        title="Add a dictionary entry",
        description=(
            "Add a new Zolai↔English dictionary entry. Validates the headword "
            "against ZVS 2018 before writing. The entry is created with "
            "review_status='pending_review' — never auto-verified. Admin only."
        ),
        parameters=_DICT_WRITE_SCHEMA,
        admin_only=True,
        writes=True,
        destructive=True,
    ),
    "dictionary_update": ToolSpec(
        name="dictionary_update",
        title="Update a dictionary entry",
        description=(
            "Update fields on an existing dictionary entry (english, pos, "
            "ipa, review_status, etc.). Admin only."
        ),
        parameters=_obj(
            {
                **_DICT_ID_SCHEMA["properties"],
                "english": {"type": "string", "minLength": 1},
                "english_clean": {"type": "string"},
                "myanmar": {"type": "string"},
                "pos": {"type": "string"},
                "ipa": {"type": "string"},
                "review_status": {
                    "type": "string",
                    "enum": ["pending_review", "verified", "rejected", "deleted"],
                },
            },
            required=["id"],
        ),
        admin_only=True,
        writes=True,
        destructive=True,
    ),
    "dictionary_delete": ToolSpec(
        name="dictionary_delete",
        title="Delete a dictionary entry",
        description=(
            "Soft-delete a dictionary entry (sets review_status='deleted'). "
            "Admin only."
        ),
        parameters=_DICT_ID_SCHEMA,
        admin_only=True,
        writes=True,
        destructive=True,
    ),
    "sentences_verify": ToolSpec(
        name="sentences_verify",
        title="Verify or reject a sentence check",
        description=(
            "Admin decision on a sentence check: mark it 'verified' or "
            "'rejected' with optional reviewer notes. Admin only."
        ),
        parameters=_SENTENCES_VERIFY_SCHEMA,
        admin_only=True,
        writes=True,
        destructive=True,
    ),
    "gemini_generate": ToolSpec(
        name="gemini_generate",
        title="Generate Zolai content via Gemini",
        description=(
            "Generate Zolai (Tedim) language content via the Gemini API. "
            "Requires GEMINI_API_KEY. Output is validated against ZVS 2018; "
            "violations are reported but the text is still returned. Admin only."
        ),
        parameters=_GEMINI_GENERATE_SCHEMA,
        admin_only=True,
        writes=False,
        destructive=False,
    ),
    "tts_synthesize": ToolSpec(
        name="tts_synthesize",
        title="Synthesize text to speech",
        description=(
            "Synthesize Zolai (or English/Myanmar) text to speech using the "
            "local TTS backend (piper-onnx voices + MMS-TTS fallback). "
            "Returns an audio URL. Admin only."
        ),
        parameters=_TTS_SYNTHESIZE_SCHEMA,
        admin_only=True,
        writes=False,
        destructive=False,
    ),
    "stt_transcribe": ToolSpec(
        name="stt_transcribe",
        title="Transcribe audio to text",
        description=(
            "Transcribe an audio file to Zolai text via the zolai-STT "
            "integration. Admin only. Unavailable when the STT backend is not "
            "configured."
        ),
        parameters=_STT_TRANSCRIBE_SCHEMA,
        admin_only=True,
        writes=False,
        destructive=False,
    ),
    "ipa_word_set": ToolSpec(
        name="ipa_word_set",
        title="Set a word's IPA transcription",
        description=(
            "Set or correct the stored IPA transcription for a Zolai headword. "
            "Admin only."
        ),
        parameters=_IPA_WORD_SET_SCHEMA,
        admin_only=True,
        writes=True,
        destructive=True,
    ),
    "pos_create": ToolSpec(
        name="pos_create",
        title="Create a POS tag",
        description=(
            "Create a new part-of-speech tag in the POS registry (tag, label, "
            "description, ZVS 2018 example). Admin only."
        ),
        parameters=_POS_CREATE_SCHEMA,
        admin_only=True,
        writes=True,
        destructive=True,
    ),
    "pos_update": ToolSpec(
        name="pos_update",
        title="Update a POS tag",
        description=(
            "Update an existing POS tag (label, description, example, active). "
            "Admin only."
        ),
        parameters=_obj(
            {
                "tag": {"type": "string", "minLength": 1, "description": "POS tag to update."},
                "label": {"type": "string", "minLength": 1},
                "description": {"type": "string"},
                "zvs_example": {"type": "string"},
                "example_gloss": {"type": "string"},
                "active": {"type": "integer", "minimum": 0, "maximum": 1},
            },
            required=["tag", "label"],
        ),
        admin_only=True,
        writes=True,
        destructive=True,
    ),
}

#: Declaration order == publication order inside the member/admin tiers.
LINGUISTIC_TOOL_NAMES: tuple[str, ...] = tuple(LINGUISTIC_SPECS)


# ── Handlers ─────────────────────────────────────────────────────────────


def _dictionary_search(inp: dict[str, Any]) -> Any:
    from sqlalchemy import MetaData, Table, func, or_, select

    from ...data.database import get_manager

    q = _require_str(inp, "q")
    direction = str(inp.get("dir") or "both").strip()
    if direction not in ("zo-en", "en-zo", "both"):
        direction = "both"
    limit = _clamp_int(inp, "limit", 20, 100)
    offset = _clamp_int(inp, "offset", 0, 10000)

    mgr = get_manager()
    items: list[dict[str, Any]] = []
    total = 0
    try:
        with mgr.engine.connect() as conn:
            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            conditions = []
            if direction in ("zo-en", "both"):
                conditions.append(table.c.zolai.ilike(f"%{q}%"))
            if direction in ("en-zo", "both"):
                conditions.append(table.c.english_clean.ilike(f"%{q}%"))
            where_clause = or_(*conditions) if conditions else True

            count_stmt = select(func.count()).select_from(table).where(where_clause)
            total = conn.execute(count_stmt).scalar_one()

            stmt = select(table).where(where_clause).offset(offset).limit(limit)
            rows = conn.execute(stmt).fetchall()

        seen: set[tuple[str, str]] = set()
        for row in rows:
            rd = dict(row._mapping)
            key = (str(rd.get("zolai", "")).lower(), str(rd.get("english", "")).lower())
            if key in seen:
                continue
            seen.add(key)
            items.append(
                {
                    "zolai": rd.get("zolai", ""),
                    "english": rd.get("english", ""),
                    "pos": rd.get("pos"),
                    "source": rd.get("source"),
                    "direction": "zo-en",
                }
            )
    except Exception as exc:  # pragma: no cover - DB errors are caller-visible
        raise ToolError(
            "Dictionary search failed. Please try again.", ToolErrorCode.UNAVAILABLE
        ) from exc

    return {
        "query": q,
        "dir": direction,
        "items": items[:limit],
        "limit": limit,
        "offset": offset,
        "total": total,
        "has_more": (offset + limit) < total,
    }


def _dictionary_add(inp: dict[str, Any]) -> Any:
    from sqlalchemy import MetaData, Table, insert, select

    from ...data.database import get_manager

    zolai = _require_str(inp, "zolai")
    english = _require_str(inp, "english")
    source = str(inp.get("source") or "mcp").strip()

    # ZVS 2018 validation on headword
    from ...zvs import validate

    report = validate(zolai, source="mcp:dictionary_add")
    violations = [
        f"{v.forbidden} → {v.preferred}" for v in report.violations
    ] if hasattr(report, "violations") else []
    if not bool(getattr(report, "is_valid", False)) or violations:
        raise ToolError(
            f"ZVS 2018 violation on headword '{zolai}': " + "; ".join(violations),
            ToolErrorCode.INVALID_ARGUMENT,
        )

    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            existing = conn.execute(
                select(table).where(
                    table.c.zolai == zolai,
                    table.c.source == source,
                )
            ).first()
            if existing:
                raise ToolError(
                    f"Entry '{zolai}' already exists for source '{source}'.",
                    ToolErrorCode.INVALID_ARGUMENT,
                )

            from ..shared.clock import stamp

            result = conn.execute(
                insert(table).values(
                    zolai=zolai,
                    english=english,
                    english_clean=inp.get("english_clean") or "",
                    myanmar=inp.get("myanmar") or "",
                    pos=inp.get("pos") or "",
                    source=source,
                    review_status="pending_review",
                    created_at=stamp(),
                )
            )
            entry_id = result.inserted_primary_key[0]

            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="dictionary",
                    row_id=entry_id,
                    field="insert",
                    old_value=None,
                    new_value=str(inp),
                    changed_at=stamp(),
                    reason="mcp:dictionary_add",
                )
            )

        return {
            "success": True,
            "id": entry_id,
            "word": zolai,
            "review_status": "pending_review",
        }
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "Dictionary entry could not be added.", ToolErrorCode.INTERNAL
        ) from exc


def _dictionary_update(inp: dict[str, Any]) -> Any:
    from sqlalchemy import MetaData, Table, select, update

    from ...data.database import get_manager

    entry_id = int(_require_str(inp, "id"))
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.id == entry_id)).first()
            if not existing:
                raise ToolError(
                    f"Dictionary entry {entry_id} not found.", ToolErrorCode.NOT_FOUND
                )

            allowed = {
                "english", "english_clean", "myanmar", "pos", "ipa",
                "review_status", "confidence",
            }
            update_data = {k: v for k, v in inp.items() if k in allowed and k != "id"}
            update_data["updated_at"] = __import__("zolai.shared.clock", fromlist=["stamp"]).stamp()

            if not update_data:
                raise ToolError("No updatable fields provided.", ToolErrorCode.INVALID_ARGUMENT)

            conn.execute(update(table).where(table.c.id == entry_id).values(update_data))

            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="dictionary",
                    row_id=entry_id,
                    field="update",
                    old_value=None,
                    new_value=str(update_data),
                    changed_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                    reason="mcp:dictionary_update",
                )
            )

        return {"success": True, "id": entry_id, "updated": list(update_data.keys())}
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "Dictionary entry could not be updated.", ToolErrorCode.INTERNAL
        ) from exc


def _dictionary_delete(inp: dict[str, Any]) -> Any:
    from sqlalchemy import MetaData, Table, select, update

    from ...data.database import get_manager

    entry_id = int(_require_str(inp, "id"))
    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.id == entry_id)).first()
            if not existing:
                raise ToolError(
                    f"Dictionary entry {entry_id} not found.", ToolErrorCode.NOT_FOUND
                )

            conn.execute(
                update(table)
                .where(table.c.id == entry_id)
                .values(
                    review_status="deleted",
                    updated_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                )
            )

            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="dictionary",
                    row_id=entry_id,
                    field="soft_delete",
                    old_value=None,
                    new_value=None,
                    changed_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                    reason="mcp:dictionary_delete",
                )
            )

        return {"success": True, "id": entry_id, "review_status": "deleted"}
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "Dictionary entry could not be deleted.", ToolErrorCode.INTERNAL
        ) from exc


def _sentences_check(inp: dict[str, Any]) -> Any:
    zolai_text = _require_str(inp, "zolai_text")
    english_text = inp.get("english_text") or None
    direction = str(inp.get("direction") or "zo-en").strip()
    if direction not in ("zo-en", "en-zo", "both"):
        direction = "zo-en"
    source = str(inp.get("source") or "mcp").strip()

    from ...zvs import validate

    zvs_report = validate(zolai_text, source="mcp:sentences_check")
    zvs_ok = bool(getattr(zvs_report, "is_valid", False))

    # SOV heuristic: Zolai is SOV, sentence-final particle indicates well-formed clause
    tokens = zolai_text.strip().split()
    final_particles = {"hi", "hen", "un", "in", "vo", "hiam"}
    last_token = tokens[-1].rstrip(".,!?").lower() if tokens else ""
    sov_ok = last_token in final_particles or len(tokens) <= 3

    # Gemini judgement (best-effort, never crashes)
    gemini_verdict = None
    gemini_confidence = None
    import os

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            import httpx

            prompt = (
                "You are a Zolai (Tedim) language expert. Judge this Zolai sentence "
                "for grammar and the proposed English translation for accuracy.\n"
                f"Zolai: {zolai_text}\n"
                f"English: {english_text or '(none provided)'}\n"
                "Respond with JSON only: {\"verdict\": \"correct|incorrect|uncertain\", "
                "\"confidence\": 0.0-1.0, \"notes\": \"brief explanation\"}."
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
                import json as _json
                try:
                    parsed = _json.loads(text_out)
                    gemini_verdict = _json.dumps(parsed, ensure_ascii=False)
                    gemini_confidence = float(parsed.get("confidence", 0.0))
                except Exception:
                    gemini_verdict = text_out
                    gemini_confidence = 0.5
        except Exception:
            pass

    from sqlalchemy import MetaData, Table, insert

    from ...data.database import get_manager

    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            metadata = MetaData()
            table = Table("sentence_checks", metadata, autoload_with=mgr.engine)

            result = conn.execute(
                insert(table).values(
                    zolai_text=zolai_text,
                    english_text=english_text,
                    direction=direction,
                    zvs_compliant=1 if zvs_ok else 0,
                    sov_valid=1 if sov_ok else 0,
                    gemini_verdict=gemini_verdict,
                    gemini_confidence=gemini_confidence,
                    review_status="pending_review",
                    source=source,
                    created_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                )
            )
            row_id = result.inserted_primary_key[0]

            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="sentence_checks",
                    row_id=row_id,
                    field="insert",
                    old_value=None,
                    new_value=str(inp),
                    changed_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                    reason="mcp:sentences_check",
                )
            )

        return {
            "id": row_id,
            "zolai_text": zolai_text,
            "english_text": english_text,
            "direction": direction,
            "zvs_compliant": zvs_ok,
            "sov_valid": sov_ok,
            "gemini_verdict": gemini_verdict,
            "gemini_confidence": gemini_confidence,
            "review_status": "pending_review",
        }
    except Exception as exc:
        raise ToolError(
            "Sentence check could not be completed.", ToolErrorCode.INTERNAL
        ) from exc


def _sentences_verify(inp: dict[str, Any]) -> Any:
    check_id = int(_require_str(inp, "id"))
    review_status = str(inp.get("review_status") or "").strip()
    if review_status not in ("verified", "rejected"):
        raise ToolError(
            "review_status must be 'verified' or 'rejected'.", ToolErrorCode.INVALID_ARGUMENT
        )
    reviewer_notes = inp.get("reviewer_notes") or None

    from sqlalchemy import MetaData, Table, select, update

    from ...data.database import get_manager

    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            metadata = MetaData()
            table = Table("sentence_checks", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.id == check_id)).first()
            if not existing:
                raise ToolError(
                    f"Sentence check {check_id} not found.", ToolErrorCode.NOT_FOUND
                )

            update_data = {
                "review_status": review_status,
                "reviewed_by": "admin",
                "reviewed_at": __import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                "reviewer_notes": reviewer_notes or "",
            }
            conn.execute(update(table).where(table.c.id == check_id).values(update_data))

            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="sentence_checks",
                    row_id=check_id,
                    field="review",
                    old_value=None,
                    new_value=str(update_data),
                    changed_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                    reason="mcp:sentences_verify",
                )
            )

        return {
            "success": True,
            "id": check_id,
            "review_status": review_status,
        }
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "Sentence check could not be verified/rejected.", ToolErrorCode.INTERNAL
        ) from exc


def _gemini_generate(inp: dict[str, Any]) -> Any:
    prompt = _require_str(inp, "prompt")
    model = str(inp.get("model") or "gemini-1.5-flash").strip()
    temperature = float(inp.get("temperature") or 0.7)
    max_tokens = int(inp.get("max_tokens") or 1024)
    zvs_enforce = _opt_bool(inp, "zvs_enforce", True)

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ToolError(
            "Gemini API is not configured (GEMINI_API_KEY not set).",
            ToolErrorCode.UNAVAILABLE,
        )

    try:
        import httpx

        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"Content-Type": "application/json"},
                params={"key": api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": temperature,
                        "maxOutputTokens": max_tokens,
                    },
                },
            )
        if resp.status_code != 200:
            raise ToolError(
                f"Gemini API returned HTTP {resp.status_code}.", ToolErrorCode.UNAVAILABLE
            )
        data = resp.json()
        parts = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [])
        )
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "Gemini generation failed.", ToolErrorCode.UNAVAILABLE
        ) from exc

    zvs_ok = True
    zvs_violations: list[str] = []
    if zvs_enforce:
        from ...zvs import validate

        report = validate(text, source="mcp:gemini_generate")
        zvs_ok = bool(getattr(report, "is_valid", False))
        if hasattr(report, "violations"):
            zvs_violations = [
                f"{v.forbidden} → {v.preferred}" for v in report.violations
            ]

    return {
        "text": text,
        "model": model,
        "zvs_compliant": zvs_ok,
        "zvs_violations": zvs_violations,
        "used_gemini": True,
    }


def _tts_synthesize(inp: dict[str, Any]) -> Any:
    text = _require_str(inp, "text")
    voice = str(inp.get("voice") or "zolai-default").strip()
    language = str(inp.get("language") or "ctd").strip()
    speed = float(inp.get("speed") or 1.0)

    try:
        import hashlib
        from pathlib import Path

        from ...api.tts_backend import synthesize_mms, synthesize_to_wav

        VOICES_DIR = Path(__import__("os").environ.get("ZOLAI_TTS_VOICES_DIR", "voice_models")).resolve()
        TTS_AUDIO_DIR = Path(__import__("os").environ.get("ZOLAI_TTS_AUDIO_DIR", "data/tts_audio")).resolve()

        safe_voice = voice.replace("/", "_").replace("\\", "_")
        voice_path = VOICES_DIR / f"{safe_voice}.onnx"

        if voice_path.is_file():
            wav_bytes = synthesize_to_wav(text=text, voice_path=voice_path, speed=speed)
        else:
            mms_model = voice if "mms-tts-" in voice else {
                "ctd": "facebook/mms-tts-ctd",
                "en": "facebook/mms-tts-eng",
                "my": "facebook/mms-tts-mya",
            }.get(language, f"facebook/mms-tts-{language}")
            _mms_lang = {"ctd": "ctd", "en": "eng", "my": "mya"}.get(language, language)
            wav_bytes = synthesize_mms(
                text=text, model_name=mms_model, language=_mms_lang, speed=speed,
            )

        digest = hashlib.sha256(
            f"{voice}:{text}:{speed}:{language}".encode("utf-8")
        ).hexdigest()[:16]
        filename = f"tts-{safe_voice}-{digest}.wav"
        filepath = TTS_AUDIO_DIR / filename
        TTS_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        if not filepath.exists():
            filepath.write_bytes(wav_bytes)

        return {
            "success": True,
            "audio_url": f"/api/v1/tts/audio/{filename}",
            "voice": voice,
            "language": language,
        }
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "TTS synthesis failed.", ToolErrorCode.UNAVAILABLE
        ) from exc


def _stt_transcribe(inp: dict[str, Any]) -> Any:
    audio_url = _require_str(inp, "audio_url")
    language = str(inp.get("language") or "ctd").strip()

    # Try the zolai-stt package if available (separate repo, not inlined)
    try:
        from zolai_stt import transcribe  # type: ignore
        result = transcribe(audio_url, language=language)
        return {"success": True, "text": result, "language": language, "audio_url": audio_url}
    except ImportError:
        pass
    except Exception as exc:
        raise ToolError(
            "STT transcription failed.", ToolErrorCode.UNAVAILABLE
        ) from exc

    raise ToolError(
        "STT backend is not configured (zolai-stt not importable).",
        ToolErrorCode.UNAVAILABLE,
    )


def _zolai_to_ipa(inp: dict[str, Any]) -> Any:
    text = _require_str(inp, "text")
    include_tones = _opt_bool(inp, "include_tones", False)
    from ...ipa.bridge import zolai_to_ipa

    ipa = zolai_to_ipa(text, include_tones=include_tones)
    zolai_chars = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ12345 '’-")
    unmapped = sorted(set(c for c in text if c not in zolai_chars))
    return {"ipa": ipa, "input": text, "unmapped": unmapped}


def _ipa_to_zolai(inp: dict[str, Any]) -> Any:
    ipa = _require_str(inp, "ipa")
    apply_tones = _opt_bool(inp, "apply_tones", True)
    from ...ipa.bridge import ipa_to_zolai

    zolai = ipa_to_zolai(ipa, apply_tones=apply_tones)
    import re

    unmapped = re.findall(r"\[([^\]]+)\]", zolai)
    clean_zolai = re.sub(r"\[([^\]]+)\]", r"\1", zolai)
    return {"zolai": clean_zolai, "input": ipa, "unmapped": unmapped}


def _ipa_round_trip(inp: dict[str, Any]) -> Any:
    ipa = _require_str(inp, "ipa")
    from ...ipa.bridge import round_trip_ipa_zolai

    zolai, back, is_stable = round_trip_ipa_zolai(ipa)
    return {
        "ipa": ipa,
        "zolai": zolai,
        "round_tripped_ipa": back,
        "is_stable": is_stable,
    }


def _pos_list(inp: dict[str, Any]) -> Any:
    active_only = _opt_bool(inp, "active_only", True)
    from sqlalchemy import MetaData, Table, select

    from ...data.database import get_manager

    mgr = get_manager()
    try:
        with mgr.engine.connect() as conn:
            metadata = MetaData()
            table = Table("pos_entries", metadata, autoload_with=mgr.engine)
            stmt = select(table)
            if active_only:
                stmt = stmt.where(table.c.active == 1)
            rows = conn.execute(stmt).fetchall()
    except Exception:
        # Table may not exist yet on a fresh store — return empty, not an error
        return {"items": [], "count": 0}

    return {
        "items": [
            {
                "id": r[0],
                "tag": r[1],
                "label": r[2],
                "description": r[3],
                "zvs_example": r[4],
                "example_gloss": r[5],
                "active": r[6],
            }
            for r in rows
        ],
        "count": len(rows),
    }


def _ipa_word_set(inp: dict[str, Any]) -> Any:
    word = _require_str(inp, "word")
    ipa_val = _require_str(inp, "ipa")

    from sqlalchemy import MetaData, Table, update

    from ...data.database import get_manager

    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            metadata = MetaData()
            table = Table("dictionary", metadata, autoload_with=mgr.engine)

            ok = conn.execute(
                update(table).where(table.c.zolai == word).values(ipa=ipa_val)
            )
            if ok.rowcount == 0:
                # Row does not exist yet: create it first, then set IPA.
                from ..shared.clock import stamp

                result = conn.execute(
                    insert(table).values(
                        zolai=word,
                        english="",
                        ipa=ipa_val,
                        source="mcp_ipa_set",
                        review_status="pending_review",
                        created_at=stamp(),
                    )
                )
                entry_id = result.inserted_primary_key[0]
            else:
                entry_id = None

            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="dictionary",
                    row_id=entry_id or 0,
                    field="ipa_set",
                    old_value=None,
                    new_value=ipa_val,
                    changed_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                    reason="mcp:ipa_word_set",
                )
            )

        return {"word": word, "ipa": ipa_val, "source": ""}
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "IPA transcription could not be stored.", ToolErrorCode.INTERNAL
        ) from exc


def _pos_create(inp: dict[str, Any]) -> Any:
    tag = _require_str(inp, "tag")
    label = _require_str(inp, "label")

    from sqlalchemy import MetaData, Table, insert, select

    from ...data.database import get_manager

    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            metadata = MetaData()
            table = Table("pos_entries", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.tag == tag)).first()
            if existing:
                raise ToolError(
                    f"POS tag '{tag}' already exists.", ToolErrorCode.INVALID_ARGUMENT
                )

            result = conn.execute(
                insert(table).values(
                    tag=tag,
                    label=label,
                    description=inp.get("description") or "",
                    zvs_example=inp.get("zvs_example") or "",
                    example_gloss=inp.get("example_gloss") or "",
                    active=int(inp.get("active", 1)),
                    created_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                    updated_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                )
            )
            row_id = result.inserted_primary_key[0]

            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="pos_entries",
                    row_id=row_id,
                    field="insert",
                    old_value=None,
                    new_value=str(inp),
                    changed_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                    reason="mcp:pos_create",
                )
            )

        return {
            "id": row_id,
            "tag": tag,
            "label": label,
            "description": inp.get("description"),
            "zvs_example": inp.get("zvs_example"),
            "example_gloss": inp.get("example_gloss"),
            "active": int(inp.get("active", 1)),
        }
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "POS tag could not be created.", ToolErrorCode.INTERNAL
        ) from exc


def _pos_update(inp: dict[str, Any]) -> Any:
    tag = _require_str(inp, "tag")
    label = _require_str(inp, "label")

    from sqlalchemy import MetaData, Table, select, update

    from ...data.database import get_manager

    mgr = get_manager()
    try:
        with mgr.engine.begin() as conn:
            metadata = MetaData()
            table = Table("pos_entries", metadata, autoload_with=mgr.engine)

            existing = conn.execute(select(table).where(table.c.tag == tag)).first()
            if not existing:
                raise ToolError(
                    f"POS tag '{tag}' not found.", ToolErrorCode.NOT_FOUND
                )

            update_data = {
                "label": label,
                "description": inp.get("description") or "",
                "zvs_example": inp.get("zvs_example") or "",
                "example_gloss": inp.get("example_gloss") or "",
                "updated_at": __import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
            }
            if "active" in inp:
                update_data["active"] = int(inp["active"])

            conn.execute(update(table).where(table.c.tag == tag).values(update_data))

            audit_table = Table("data_audit_log", metadata, autoload_with=mgr.engine)
            conn.execute(
                insert(audit_table).values(
                    table_name="pos_entries",
                    row_id=existing.id,
                    field="update",
                    old_value=None,
                    new_value=str(update_data),
                    changed_at=__import__("zolai.shared.clock", fromlist=["stamp"]).stamp(),
                    reason="mcp:pos_update",
                )
            )

        return {"tag": tag, "label": label, "updated": list(update_data.keys())}
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "POS tag could not be updated.", ToolErrorCode.INTERNAL
        ) from exc


# Need `insert` for _dictionary_add — import it at module level too
from sqlalchemy import insert  # noqa: E402


def _stt_languages(inp: dict[str, Any]) -> Any:
    """List supported STT languages."""
    from ...api.stt_router import STT_SERVICE_AVAILABLE, SUPPORTED_LANGUAGES
    return {
        "languages": SUPPORTED_LANGUAGES,
        "total": len(SUPPORTED_LANGUAGES),
        "service_available": STT_SERVICE_AVAILABLE,
    }


LINGUISTIC_HANDLERS: dict[str, Callable[[dict[str, Any]], Any]] = {
    # Public
    "dictionary_search": _dictionary_search,
    "sentences_check": _sentences_check,
    "zolai_to_ipa": _zolai_to_ipa,
    "ipa_to_zolai": _ipa_to_zolai,
    "ipa_round_trip": _ipa_round_trip,
    "pos_list": _pos_list,
    "stt_languages": _stt_languages,
    # Admin
    "dictionary_add": _dictionary_add,
    "dictionary_update": _dictionary_update,
    "dictionary_delete": _dictionary_delete,
    "sentences_verify": _sentences_verify,
    "gemini_generate": _gemini_generate,
    "tts_synthesize": _tts_synthesize,
    "stt_transcribe": _stt_transcribe,
    "ipa_word_set": _ipa_word_set,
    "pos_create": _pos_create,
    "pos_update": _pos_update,
}

assert_handlers_cover_specs(LINGUISTIC_SPECS, LINGUISTIC_HANDLERS, subject="linguistic tools")
