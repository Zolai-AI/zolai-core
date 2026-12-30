"""STT inference and speak-back work must not block the request event loop."""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import sys
import threading
import types
import wave
from concurrent.futures import ThreadPoolExecutor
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


def _wav_bytes(sample: bytes = b"\x00\x01") -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(sample)
    return output.getvalue()


def _speak_back_path(audio_dir: Path, text: str, language: str) -> Path:
    digest = hashlib.sha256(
        f"zolai-default:{text}:1.0:{language}".encode()
    ).hexdigest()[:16]
    return audio_dir / f"stt-zolai-default-{digest}.wav"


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
        return _wav_bytes()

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


def test_concurrent_identical_speak_back_writes_are_atomic(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    audio_dir = tmp_path / "audio"
    wav_bytes = _wav_bytes(b"\x00\x01\x02\x03")
    replace_barrier = threading.Barrier(2)
    replace_sources: list[Path] = []
    sources_lock = threading.Lock()
    real_replace = os.replace

    def synthesize_mms(**_kwargs: Any) -> bytes:
        return wav_bytes

    def synchronized_replace(source: str | os.PathLike[str], destination: str | os.PathLike[str]) -> None:
        with sources_lock:
            replace_sources.append(Path(source))
        replace_barrier.wait(timeout=2)
        real_replace(source, destination)

    monkeypatch.setattr(tts_backend, "synthesize_mms", synthesize_mms)
    monkeypatch.setattr(os, "replace", synchronized_replace)
    monkeypatch.setenv("ZOLAI_TTS_VOICES_DIR", str(tmp_path / "voices"))
    monkeypatch.setenv("ZOLAI_TTS_AUDIO_DIR", str(audio_dir))

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(stt_router._synthesize_speak_back, "Ka dam hi.", "ctd")
            for _ in range(2)
        ]
        urls = [future.result(timeout=3) for future in futures]

    assert urls[0] == urls[1]
    assert len(replace_sources) == 2
    assert replace_sources[0] != replace_sources[1]
    assert all(source.parent == audio_dir for source in replace_sources)

    final_wav = audio_dir / urls[0].rsplit("/", 1)[-1]
    with wave.open(str(final_wav), "rb") as wav:
        assert wav.getnframes() > 0
        assert wav.readframes(wav.getnframes())
    assert not list(audio_dir.glob(f".{final_wav.name}.*.tmp"))


def test_corrupt_speak_back_cache_is_replaced_with_playable_wav(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    cached_wav = _speak_back_path(audio_dir, "Ka dam hi.", "ctd")
    cached_wav.write_bytes(b"corrupt cache")
    replacement = _wav_bytes(b"\x02\x03\x04\x05")

    monkeypatch.setattr(tts_backend, "synthesize_mms", lambda **_kwargs: replacement)
    monkeypatch.setenv("ZOLAI_TTS_VOICES_DIR", str(tmp_path / "voices"))
    monkeypatch.setenv("ZOLAI_TTS_AUDIO_DIR", str(audio_dir))

    url = stt_router._synthesize_speak_back("Ka dam hi.", "ctd")

    assert url == f"/api/v1/tts/audio/{cached_wav.name}"
    assert cached_wav.read_bytes() == replacement
    with wave.open(str(cached_wav), "rb") as wav:
        assert wav.getnframes() > 0
        assert wav.readframes(wav.getnframes()) == b"\x02\x03\x04\x05"
    assert not list(audio_dir.glob(f".{cached_wav.name}.*.tmp"))


def test_valid_speak_back_cache_is_retained_without_replace(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    cached_wav = _speak_back_path(audio_dir, "Ka dam hi.", "ctd")
    cached_bytes = _wav_bytes(b"\x00\x01\x02\x03")
    cached_wav.write_bytes(cached_bytes)
    synthesis_calls = 0

    def synthesize_mms(**_kwargs: Any) -> bytes:
        nonlocal synthesis_calls
        synthesis_calls += 1
        return _wav_bytes(b"\x04\x05\x06\x07")

    def unexpected_replace(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("os.replace must not run for a valid cache entry")

    monkeypatch.setattr(tts_backend, "synthesize_mms", synthesize_mms)
    monkeypatch.setattr(os, "replace", unexpected_replace)
    monkeypatch.setenv("ZOLAI_TTS_VOICES_DIR", str(tmp_path / "voices"))
    monkeypatch.setenv("ZOLAI_TTS_AUDIO_DIR", str(audio_dir))

    url = stt_router._synthesize_speak_back("Ka dam hi.", "ctd")

    assert url == f"/api/v1/tts/audio/{cached_wav.name}"
    assert synthesis_calls == 1
    assert cached_wav.read_bytes() == cached_bytes
    assert not list(audio_dir.glob(f".{cached_wav.name}.*.tmp"))


def test_invalid_synthesized_wav_leaves_no_cache_artifact(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    audio_dir = tmp_path / "audio"
    monkeypatch.setattr(tts_backend, "synthesize_mms", lambda **_kwargs: b"not a WAV")
    monkeypatch.setenv("ZOLAI_TTS_VOICES_DIR", str(tmp_path / "voices"))
    monkeypatch.setenv("ZOLAI_TTS_AUDIO_DIR", str(audio_dir))

    with pytest.raises(ValueError, match="invalid WAV"):
        stt_router._synthesize_speak_back("Ka dam hi.", "ctd")

    assert audio_dir.is_dir()
    assert list(audio_dir.iterdir()) == []


def test_replace_failure_cleans_only_writer_owned_temporary_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    final_wav = _speak_back_path(audio_dir, "Ka dam hi.", "ctd")
    foreign_temporary = audio_dir / f".{final_wav.name}.foreign.tmp"
    foreign_temporary.write_bytes(b"owned by another writer")
    replace_source: Path | None = None

    def fail_replace(source: str | os.PathLike[str], _destination: str | os.PathLike[str]) -> None:
        nonlocal replace_source
        replace_source = Path(source)
        raise OSError("forced replace failure")

    monkeypatch.setattr(tts_backend, "synthesize_mms", lambda **_kwargs: _wav_bytes())
    monkeypatch.setattr(os, "replace", fail_replace)
    monkeypatch.setenv("ZOLAI_TTS_VOICES_DIR", str(tmp_path / "voices"))
    monkeypatch.setenv("ZOLAI_TTS_AUDIO_DIR", str(audio_dir))

    with pytest.raises(OSError, match="forced replace failure"):
        stt_router._synthesize_speak_back("Ka dam hi.", "ctd")

    assert replace_source is not None
    assert replace_source != foreign_temporary
    assert not replace_source.exists()
    assert not final_wav.exists()
    assert foreign_temporary.read_bytes() == b"owned by another writer"
    assert list(audio_dir.iterdir()) == [foreign_temporary]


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
