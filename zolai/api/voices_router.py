"""Local model voice registry — Onix, Piper, etc.

Endpoints for listing and managing local TTS model voices consumed by the
TTS studio. All routes are read-only except the upload endpoint.

Routes:
    GET  /api/v1/voices/local        — list local model voices on disk
    POST /api/v1/voices/local/upload — upload/register a local voice model
    GET  /api/v1/voices/providers    — list available voice providers
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/voices", tags=["voices"])

#: Directory holding local voice model files. Override via ZOLAI_VOICES_DIR.
VOICES_DIR = Path(os.environ.get("ZOLAI_VOICES_DIR", "data/voices")).resolve()

#: Known local voice providers and their display metadata.
PROVIDERS: list[dict[str, Any]] = [
    {
        "provider": "piper",
        "name": "Piper",
        "description": "Local neural TTS (ONNX) voices, offline-capable",
        "local_only": True,
        "model_extensions": [".onnx", ".onnx.json"],
    },
    {
        "provider": "onix",
        "name": "Onix",
        "description": "Onix local model voices",
        "local_only": True,
        "model_extensions": [".onnx", ".pt", ".pth"],
    },
    {
        "provider": "local",
        "name": "Local",
        "description": "Generic local voice models",
        "local_only": True,
        "model_extensions": [".onnx", ".pt", ".pth", ".wav"],
    },
]


def _provider_by_name(name: str) -> dict[str, Any] | None:
    for p in PROVIDERS:
        if p["provider"] == name:
            return p
    return None


@router.get("/local", summary="List local model voices on disk")
def list_local_voices() -> dict[str, Any]:
    """Scan the voices directory and return discovered local voices."""
    voices: list[dict[str, Any]] = []
    if not VOICES_DIR.exists():
        return {"count": 0, "voices": [], "voices_dir": str(VOICES_DIR)}

    for entry in sorted(VOICES_DIR.iterdir()):
        if not entry.is_file():
            continue
        suffix = entry.suffix.lower()
        if suffix not in {".onnx", ".pt", ".pth", ".wav", ".json"}:
            continue
        # Infer provider from filename prefix (e.g. "piper-en_US-lessac-medium.onnx")
        stem = entry.stem
        provider = "local"
        for p in PROVIDERS:
            if stem.startswith(p["provider"]):
                provider = p["provider"]
                break
        voices.append(
            {
                "voice_key": stem,
                "provider": provider,
                "filename": entry.name,
                "path": str(entry),
                "size_bytes": entry.stat().st_size,
                "model_extension": suffix,
                "is_active": True,
            }
        )

    return {
        "count": len(voices),
        "voices": voices,
        "voices_dir": str(VOICES_DIR),
    }


@router.post("/local/upload", summary="Upload a local voice model file")
async def upload_local_voice(file: UploadFile = File(...)) -> dict[str, Any]:
    """Save an uploaded voice model file into the voices directory."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    suffix = Path(file.filename).suffix.lower()
    allowed = {".onnx", ".pt", ".pth", ".wav", ".json"}
    if suffix not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{suffix}'. Allowed: {', '.join(sorted(allowed))}",
        )

    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    dest = VOICES_DIR / file.filename

    try:
        contents = await file.read()
        dest.write_bytes(contents)
    except Exception as exc:  # noqa: BLE001 — surface as HTTP error
        logger.exception("Failed to write voice file %s", dest)
        raise HTTPException(
            status_code=500,
            detail=f"Could not write voice file: {type(exc).__name__}",
        ) from exc

    return {
        "ok": True,
        "voice_key": dest.stem,
        "provider": "local",
        "filename": dest.name,
        "path": str(dest),
        "size_bytes": dest.stat().st_size,
    }


@router.get("/providers", summary="List available voice providers")
def list_voice_providers() -> dict[str, Any]:
    """Return the registered voice providers (Onix, Piper, local)."""
    return {
        "count": len(PROVIDERS),
        "providers": PROVIDERS,
    }
