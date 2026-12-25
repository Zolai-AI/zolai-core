"""The ``zolai_context`` tool family — native Zolai expertise via MCP context injection.

Every AI model that connects to the zolai-core MCP endpoint can become
natively expert in Zolai (Tedim; ISO 639-3 ``ctd``) **without training**:
call ``zolai_system_prompt`` once to get a complete system prompt, then
call ``zolai_context`` with each user message to retrieve retrieved context
(dictionary matches, Bible examples, grammar hints, ZVS 2018 validation)
formatted for injection into the model's prompt.

All handlers are in-process, read-only, DB-first calls — zero sockets, zero
network, zero model training.  Everything is grounded in the canonical corpus:
the dictionary table, Bible verses, grammar patterns, and the ZVS 2018 rule
registry.  Nothing is ever invented.

Authority: **public** — every caller, anonymous or keyed, may use these tools.
This is the founder's explicit decision: Zolai language expertise is a public
good, not a member-gated capability.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .family import assert_handlers_cover_specs
from .types import ToolError, ToolSpec

_OBJ = "object"


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": _OBJ, "properties": properties, "required": required or []}

_TEXT_SCHEMA = _obj(
    {
        "text": {
            "type": "string",
            "minLength": 1,
            "description": "A Zolai sentence or passage to build context for.",
        },
    },
    required=["text"],
)

_MAX_TOKENS_SCHEMA = _obj(
    {
        "max_tokens": {
            "type": "integer",
            "minimum": 50,
            "maximum": 2000,
            "description": "Approximate token budget for the context (default 800).",
        },
    },
)

_LEVEL_SCHEMA = _obj(
    {
        "level": {
            "type": "string",
            "enum": ["basic", "comprehensive"],
            "description": "'basic' = core grammar + vocabulary; 'comprehensive' = "
            "adds phonology, morphology, orthography, and full attestation rules.",
        },
    },
)

_INCLUDE_EXAMPLES_SCHEMA = _obj(
    {
        "include_examples": {
            "type": "boolean",
            "description": "Include example sentences in the system prompt (default true).",
        },
    },
)


# ── Specs ────────────────────────────────────────────────────────────────────

ZOLAI_CONTEXT_SPECS: dict[str, ToolSpec] = {
    "zolai_context": ToolSpec(
        name="zolai_context",
        description=(
            "Retrieve Zolai (Tedim) language context for a user message: grammar "
            "rules (SOV word order, ergative 'in', negation 'kei', question "
            "'hiam'), ZVS 2018 orthography, dictionary matches, Bible examples, "
            "and phrase evidence — formatted for injection into a model's system "
            "prompt so any AI answers natively in Zolai without training."
        ),
        parameters=_obj(
            {
                "text": _TEXT_SCHEMA["properties"]["text"],
                "max_tokens": _MAX_TOKENS_SCHEMA["properties"]["max_tokens"],
            },
            required=["text"],
        ),
        title="Zolai language context",
        destructive=False,
    ),
    "zolai_system_prompt": ToolSpec(
        name="zolai_system_prompt",
        description=(
            "Return a complete system prompt that makes any AI model natively "
            "expert in Zolai (Tedim) without training: language overview, SOV "
            "word order, ergative 'in', negation 'kei', ZVS 2018 orthography, "
            "core vocabulary, example sentences, and the honesty contract "
            "(retrieval-only, never invent words)."
        ),
        parameters=_obj(
            {
                "level": _LEVEL_SCHEMA["properties"]["level"],
                "include_examples": _INCLUDE_EXAMPLES_SCHEMA["properties"][
                    "include_examples"
                ],
            },
        ),
        title="Zolai system prompt",
        destructive=False,
    ),
}

#: Tool names in this family — kept in sync with :data:`ZOLAI_CONTEXT_SPECS`.
ZOLAI_CONTEXT_TOOL_NAMES: tuple[str, ...] = tuple(ZOLAI_CONTEXT_SPECS.keys())


# ── Handlers ─────────────────────────────────────────────────────────────────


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


def _zolai_context(inp: dict[str, Any]) -> Any:
    """Build Zolai language context for a user message.

    Combines grammar rules, dictionary lookups, Bible examples, phrase
    evidence, and ZVS 2018 validation hints into a single context block
    formatted for system-prompt injection.
    """
    text = _require_str(inp, "text")
    max_tokens = _clamp_int(inp, "max_tokens", 800, 2000)

    from ...api.rag_context import build_zolai_context

    rag_context = build_zolai_context(text, max_tokens=max_tokens)

    # Add the immutable grammar core — always present, never invented.
    grammar_core = (
        "## Zolai grammar core (ZVS 2018)\n"
        "- Word order: SOV (Subject–Object–Verb).\n"
        "- Transitive subjects take the ergative marker ``in``.\n"
        "- Negation: ``kei`` (not ``lo``).\n"
        "- Yes/no questions end with ``hiam``.\n"
        "- Never use ``uh`` with plural ``i``.\n"
        "- Third-person direction particle: ``hong`` (toward speaker).\n"
    )

    # Combine: grammar core first (stable), then retrieved context (dynamic).
    parts: list[str] = [grammar_core]
    if rag_context and rag_context != "No Zolai context found.":
        parts.append(f"## Retrieved context for: {text}\n{rag_context}")

    context = "\n".join(parts)

    # Enforce the token budget crudely (whitespace-split estimate).
    if len(context.split()) > max_tokens:
        context = " ".join(context.split()[:max_tokens]) + " …"

    return {
        "context": context,
        "input_text": text,
        "max_tokens": max_tokens,
        "sources": ["dictionary", "bible_verses", "phrases", "grammar_patterns", "zvs_2018"],
    }


def _zolai_system_prompt(inp: dict[str, Any]) -> Any:
    """Return a complete system prompt making any model natively Zolai-expert."""
    level = str(inp.get("level") or "comprehensive").strip()
    if level not in ("basic", "comprehensive"):
        raise ToolError("level must be 'basic' or 'comprehensive'")
    include_examples = bool(inp.get("include_examples", True))

    core = (
        "You are a native expert in Zolai (Tedim; ISO 639-3 ``ctd``), a "
        "Sino-Tibetan language of Chin State (Myanmar) and Mizoram/Manipur "
        "(India), written in the ZVS 2018 orthography.\n\n"
        "## Core grammar rules — never violate\n"
        "1. Word order is SOV (Subject–Object–Verb).\n"
        "2. Transitive subjects take the ergative marker ``in``.\n"
        "3. Negation uses ``kei`` (never ``lo``).\n"
        "4. Yes/no questions end with ``hiam``.\n"
        "5. Never use ``uh`` with plural ``i``.\n"
        "6. Third-person direction particle ``hong`` marks motion toward the speaker.\n"
    )

    orthography = (
        "\n## Orthography (ZVS 2018)\n"
        "Validate every Zolai word against ZVS 2018 before outputting. "
        "When uncertain, say ``Ka thei kei hi`` ('I don't know') and ask — "
        "never invent a Zolai word, meaning, or translation.\n"
    )

    honesty = (
        "\n## Honesty contract (retrieval-only)\n"
        "All Zolai answers come from the corpus (dictionary, Bible, grammar "
        "patterns) retrieved via the ``zolai_context`` tool. Report "
        "``retrieval_only: true`` when no provider key is set. Never invent "
        "a word, a meaning, a gloss, or a translation. If a word is not "
        "attested, say so plainly.\n"
    )

    vocab = (
        "\n## Core vocabulary (attested)\n"
        "- ``kum`` = hello / greet\n"
        "- ``pasian`` = God\n"
        "- ``topa`` = Lord\n"
        "- ``gam`` = place\n"
        "- ``vantung`` = heaven\n"
        "- ``tui`` = water\n"
        "- ``mi`` = person\n"
        "- ``numei`` = woman\n"
        "- ``sing`` = tree\n"
        "- ``lungdam`` = thank you\n"
        "- ``aw`` = yes\n"
        "- ``ai`` = no\n"
        "- ``hoih`` / ``cidam`` = good\n"
        "- ``koh`` / ``sia`` = bad\n"
        "- ``ka dam hi`` = I am well\n"
    )

    examples = (
        "\n## Example sentences (attested)\n"
        "- ``Kum.`` = Hello.\n"
        "- ``Lungdam.`` = Thank you.\n"
        "- ``Ka dam hi.`` = I am well.\n"
        "- ``Pasian in vantung a piangsak hi.`` = God created heaven (Genesis 1:1).\n"
        "- ``Pasian in ka it hi.`` = I love God.\n"
    ) if include_examples else ""

    if level == "comprehensive":
        phonology = (
            "\n## Phonology\n"
            "- 26 consonants, 9 vowels, syllable pattern (C)V(V)(C)T.\n"
            "- ZVS 2018: 4-tone system.\n"
        )
        morphology = (
            "\n## Morphology\n"
            "- Ergative ``in`` marks transitive agents.\n"
            "- Directional particle ``hong`` (toward speaker).\n"
            "- Negation particle ``kei``.\n"
            "- Question particle ``hiam``.\n"
        )
        attestation = (
            "\n## Attestation rules\n"
            "- Every Zolai word must be attested in the dictionary or Bible.\n"
            "- Bible-derived content (proverbs, songs, canonical paragraphs, "
            "bible_verses) is reference-only — read only, never insert or edit.\n"
            "- The ``translations_news`` table is English→Myanmar, not Zolai — "
            "never use it for Zolai output.\n"
        )
    else:
        phonology = ""
        morphology = ""
        attestation = ""

    prompt = (
        "You are a Zolai (Tedim) language expert. Answer in Zolai whenever "
        "possible, with English glosses for clarity.\n"
        + core
        + orthography
        + honesty
        + vocab
        + examples
        + phonology
        + morphology
        + attestation
        + "\n"
    )

    return {
        "system_prompt": prompt,
        "level": level,
        "include_examples": include_examples,
    }


ZOLAI_CONTEXT_HANDLERS: dict[str, Callable[[dict[str, Any]], Any]] = {
    "zolai_context": _zolai_context,
    "zolai_system_prompt": _zolai_system_prompt,
}

# Same coherence gate the other families run: a spec with no handler, or a
# handler with no spec, is a start-up failure and never a published tool that
# errors on every call.
assert_handlers_cover_specs(ZOLAI_CONTEXT_SPECS, ZOLAI_CONTEXT_HANDLERS, subject="zolai_context tools")
