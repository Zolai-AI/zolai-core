"""STT inference and speak-back work must not block the request event loop."""

from __future__ import annotations

import asyncio
import sys
import threading
import types
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from zolai.api import stt_router, tts_backend


@pytest.fixture()
def application(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setattr(stt_router, "STT_SERVICE_AVAILABLE", True)
    app = FastAPI()
    app.include_router(stt_router.router)

    @app.get("/heartbeat")
    async def heartbeat() -> dict[str, bool]:
        return {"alive": True}

    return app


def _install_backend(monkeypatch: pytest.MonkeyPatch, transcribe: Callable[..., Any]) -> None:
    backend = types.ModuleType("zolai_stt")
    backend.transcribe = transcribe  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "zolai_stt", backend)


def _post(client: TestClient, language: str = "ctd") -> httpx.Response:
    return client.post(
        "/api/v1/stt/transcribe",
        files={"audio": ("sample.wav", b"RIFFtest", "audio/wav")},
        data={"language": language},
    )


def test_transcription_and_synthesis_run_without_an_event_loop(
    application: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    seen: set[str] = set()

    def transcribe(audio: Any, *, language: str) -> str:
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        assert audio.read(4) == b"RIFF"
        seen.add(f"stt:{language}")
        return "Ka dam hi."

    def synthesize_mms(**kwargs: Any) -> bytes:
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        seen.add(f"tts:{kwargs['language']}")
        return b"WAVE"

    _install_backend(monkeypatch, transcribe)
    monkeypatch.setattr(tts_backend, "synthesize_mms", synthesize_mms)
    monkeypatch.setenv("ZOLAI_TTS_VOICES_DIR", str(tmp_path / "voices"))
    monkeypatch.setenv("ZOLAI_TTS_AUDIO_DIR", str(tmp_path / "audio"))

    response = _post(TestClient(application))

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "text": "Ka dam hi.",
        "language": "ctd",
        "confidence": None,
        "service_available": True,
        "note": None,
        "audio_url": body["audio_url"],
    }
    assert body["audio_url"].startswith("/api/v1/tts/audio/stt-zolai-default-")
    assert seen == {"stt:ctd", "tts:ctd"}
    assert len(list((tmp_path / "audio").glob("*.wav"))) == 1


@pytest.mark.anyio
async def test_blocked_transcription_does_not_block_heartbeat(
    application: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    release = threading.Event()

    def transcribe(*_args: Any, **_kwargs: Any) -> str:
        started.set()
        assert release.wait(timeout=2)
        return ""

    _install_backend(monkeypatch, transcribe)
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        request = asyncio.create_task(
            client.post(
                "/api/v1/stt/transcribe",
                files={"audio": ("sample.wav", b"RIFF", "audio/wav")},
                data={"language": "ctd"},
            )
        )
        try:
            did_start = await asyncio.wait_for(asyncio.to_thread(started.wait, 1), timeout=1.5)
            assert did_start, "transcription worker did not start"
            heartbeat = await asyncio.wait_for(client.get("/heartbeat"), timeout=0.5)
            assert heartbeat.json() == {"alive": True}
        finally:
            release.set()
        response = await asyncio.wait_for(request, timeout=1)

    assert response.status_code == 200


def test_disabled_service_shape_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stt_router, "STT_SERVICE_AVAILABLE", False)
    app = FastAPI()
    app.include_router(stt_router.router)

    response = _post(TestClient(app), language="en")

    assert response.status_code == 200
    assert response.json() == {
        "text": "",
        "language": "en",
        "confidence": None,
        "service_available": False,
        "note": (
            "STT service not yet wired. Deploy zolai-stt and set "
            "STT_SERVICE_AVAILABLE=True to enable transcription."
        ),
        "audio_url": None,
    }


def test_unsupported_language_shape_is_unchanged(application: FastAPI) -> None:
    response = _post(TestClient(application), language="fr")

    assert response.status_code == 400
    assert response.json() == {
        "detail": "Unsupported language 'fr'. Supported: ['ctd', 'en', 'my']"
    }


def test_missing_backend_keeps_success_shape(
    application: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "zolai_stt", None)

    response = _post(TestClient(application))

    assert response.status_code == 200
    assert response.json() == {
        "text": "",
        "language": "ctd",
        "confidence": None,
        "service_available": True,
        "note": None,
        "audio_url": None,
    }


def test_transcription_failure_keeps_sanitized_error(
    application: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("private backend failure")

    _install_backend(monkeypatch, fail)

    response = _post(TestClient(application))

    assert response.status_code == 500
    assert response.json() == {
        "detail": {
            "error": "transcription_failed",
            "message": "Speech transcription failed. Retry in a few seconds.",
        }
    }
    assert "private backend failure" not in response.text


def test_speak_back_failure_still_returns_transcription(
    application: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_backend(monkeypatch, lambda *_args, **_kwargs: "Ka dam hi.")

    def fail_synthesis(*_args: Any, **_kwargs: Any) -> bytes:
        raise RuntimeError("synthesis unavailable")

    monkeypatch.setattr(tts_backend, "synthesize_mms", fail_synthesis)

    response = _post(TestClient(application))

    assert response.status_code == 200
    assert response.json() == {
        "text": "Ka dam hi.",
        "language": "ctd",
        "confidence": None,
        "service_available": True,
        "note": None,
        "audio_url": None,
    }
