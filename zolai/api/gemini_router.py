"""
Gemini content generation API router.

Mounted under ``/api/v1/gemini`` (registered **before** the ``server.py`` catch-all):

- ``POST /api/v1/gemini/generate`` — Gemini content generation for Zolai language content

Public surface (read-side generation): anonymous callers may request generation.
Generated Zolai text is validated against ZVS 2018 before being returned.
Requires GEMINI_API_KEY env var — returns 503 when not configured.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .errors import api_error, internal_http_error

router = APIRouter(prefix="/api/v1/gemini", tags=["gemini"])


class GeminiGenerateRequest(BaseModel):
    """POST /gemini/generate body."""
    prompt: str = Field(..., min_length=1, description="Generation prompt")
    model: str = Field(default="gemini-1.5-flash", description="Gemini model id")
    temperature: float = Field(default=0.7, ge=0.0, le=2.0, description="Sampling temperature")
    max_tokens: int = Field(default=1024, ge=1, le=8192, description="Max output tokens")
    zvs_enforce: bool = Field(default=True, description="Re-run ZVS 2018 check on output")


class GeminiGenerateResponse(BaseModel):
    """Generation response."""
    text: str
    model: str
    zvs_compliant: bool
    zvs_violations: list[str]
    used_gemini: bool


def _gemini_generate(
    prompt: str,
    model: str,
    temperature: float,
    max_tokens: int,
) -> tuple[str, bool]:
    """Call the Gemini API. Returns (text, success). Never raises."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "", False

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
        if resp.status_code == 200:
            data = resp.json()
            parts = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [])
            )
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
            return text, True
    except Exception:
        pass
    return "", False


def _zvs_check(text: str) -> tuple[bool, list[str]]:
    """Validate generated Zolai text against ZVS 2018."""
    from ..zvs import validate

    report = validate(text, source="api:gemini")
    violations = [
        f"{v[0]} → {v[1]}" for v in report.get("violations", [])
    ]
    return bool(report.get("is_compliant", False)), violations


@router.post("/generate", response_model=GeminiGenerateResponse, summary="Gemini content generation")
def gemini_generate(body: GeminiGenerateRequest) -> GeminiGenerateResponse:
    """Generate Zolai language content via Gemini.

    The prompt should request Zolai (Tedim) output.  The response is validated
    against ZVS 2018; violations are reported but the text is still returned
    (caller decides whether to use it).
    """
    text, used_gemini = _gemini_generate(
        body.prompt, body.model, body.temperature, body.max_tokens
    )

    if not used_gemini:
        raise HTTPException(
            status_code=503,
            detail=api_error(
                "gemini_unavailable",
                "Gemini API is not configured (GEMINI_API_KEY not set) or the request failed.",
            ),
        )

    zvs_ok, zvs_violations = _zvs_check(text) if body.zvs_enforce else (True, [])

    return GeminiGenerateResponse(
        text=text,
        model=body.model,
        zvs_compliant=zvs_ok,
        zvs_violations=zvs_violations,
        used_gemini=True,
    )
