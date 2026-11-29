"""AI SDK UI Message Stream encoder (the wire format ``useChat`` speaks).

Zolai's chat/agent surfaces are driven by the Vercel AI SDK (``ai`` +
``@ai-sdk/react``) on every frontend. The SDK's HTTP transport expects a
``text/event-stream`` whose ``data:`` frames are JSON ``UIMessageChunk``
objects — ``start`` → ``start-step`` → parts → ``finish`` — closed with
``data: [DONE]``.

This module owns that encoding so routers stay about *what* the run did,
not *how* bytes reach the browser:

- :func:`stream_open` — the frames flushed the moment a route is hit, so
  ``useChat`` shows a live assistant message instead of an empty wait.
- progress frames (:func:`tool_progress` / :func:`phase_progress`) are
  ``transient`` data parts: they drive the UI's live activity line but
  never persist into the message, which keeps the final transcript to
  the authoritative payload.
- :func:`stream_body` — the finished payload: tool trace, citations,
  honest mode/provider status (:data:`STATUS_PART`), and the answer's
  text deltas.
- :func:`stream_error` — a stream that fails honestly (one ``error``
  chunk, never a plausible-looking answer).
- :func:`sse` / :func:`ui_stream` — chunk dicts in, SSE frames out.

Honesty contract (AGENTS §2): a chunk never invents status. A
retrieval-only fallback ships ``retrieval_only: true`` in its
``data-status`` part exactly as the JSON route reports it.
"""

from __future__ import annotations

import json
import queue
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator
from typing import Any

#: Max characters per ``text-delta``. Providers answer non-streamed (one
#: completion per turn), so the text is chunked only to keep frames small —
#: never to fake token timing.
TEXT_DELTA_CHARS = 640

#: Chunk name of the honest status part shared by every streamed route
#: (assistant chat, agent runs, learning tasks). Frontends type this part
#: in ``@zolai/ai-kit`` — keep the shape in sync with the kit.
STATUS_PART = "status"

#: Headers every UI message stream response carries. ``X-Accel-Buffering``
#: keeps nginx (the mcp/api.zolai.space front) from buffering the stream;
#: the ``x-vercel-ai-ui-message-stream`` marker is what the AI SDK sets on
#: v1 UI streams itself.
UI_STREAM_HEADERS: dict[str, str] = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
    "x-vercel-ai-ui-message-stream": "v1",
}


def new_part_id() -> str:
    """A fresh part id (``useChat`` keys data parts by it)."""
    return uuid.uuid4().hex


def new_text_id() -> str:
    """A fresh text-part id (``useChat`` groups deltas by it)."""
    return uuid.uuid4().hex


def sse(chunk: dict[str, Any]) -> str:
    """Encode one UIMessageChunk as an SSE ``data:`` frame."""
    return f"data: {json.dumps(chunk, ensure_ascii=False, separators=(',', ':'))}\n\n"


def sse_done() -> str:
    return "data: [DONE]\n\n"


def ui_stream(chunks: Iterable[dict[str, Any]]) -> Iterator[str]:
    """Frame an iterable of chunk dicts as SSE, closing with ``[DONE]``."""
    for chunk in chunks:
        yield sse(chunk)
    yield sse_done()


def data_chunk(
    name: str,
    value: Any,
    *,
    part_id: str | None = None,
    transient: bool = False,
) -> dict[str, Any]:
    """A typed custom part (``data-<name>``).

    ``part_id`` makes each part independently addressable in the UI
    message's parts array; ``transient`` keeps progress-only parts out of
    the persisted message entirely (the AI SDK drops them from the
    transcript after handing them to ``onData``).
    """
    chunk: dict[str, Any] = {
        "type": f"data-{name}",
        "id": part_id or new_part_id(),
        "data": value,
    }
    if transient:
        chunk["transient"] = True
    return chunk


def tool_progress(event: dict[str, Any]) -> dict[str, Any]:
    """Transient live activity frame for one tool call (loop's sink shape:
    ``{"name", "status", "latency_ms", "turn"}``)."""
    return data_chunk(
        "progress",
        {
            "kind": "tool",
            "name": str(event.get("name") or ""),
            "status": str(event.get("status") or ""),
            "turn": event.get("turn"),
            "latency_ms": event.get("latency_ms"),
        },
        transient=True,
    )


def phase_progress(phase: str, info: dict[str, Any] | None = None) -> dict[str, Any]:
    """Transient progress frame for one orchestrator/learning phase."""
    return data_chunk(
        "progress",
        {"kind": "phase", "phase": phase, **(info or {})},
        transient=True,
    )


def stream_open(message_id: str | None = None) -> Iterator[dict[str, Any]]:
    """The frames flushed before any work finishes.

    The first ``data-status`` part says ``phase: "running"`` so a UI can
    render an honest activity line (no provider has answered yet); the
    finished payload replaces it with the authoritative status in
    :func:`stream_body`.
    """
    yield {"type": "start", **({"messageId": message_id} if message_id else {})}
    yield {"type": "start-step"}
    yield data_chunk(STATUS_PART, {"phase": "running"}, part_id="status")


def stream_error(message: str, *, message_id: str | None = None) -> Iterator[dict[str, Any]]:
    """A stream that fails honestly: ``start`` → ``error`` → ``finish``.

    Used when the run raised before producing a payload — ``useChat``
    surfaces ``error`` as the message's error state instead of leaving an
    empty assistant bubble.
    """
    yield {"type": "start", **({"messageId": message_id} if message_id else {})}
    yield {"type": "start-step"}
    yield {"type": "error", "errorText": message}
    yield {"type": "finish-step"}
    yield {"type": "finish"}


def _text_chunks(text: str, text_id: str) -> Iterator[dict[str, Any]]:
    yield {"type": "text-start", "id": text_id}
    for i in range(0, len(text), TEXT_DELTA_CHARS):
        yield {"type": "text-delta", "id": text_id, "delta": text[i : i + TEXT_DELTA_CHARS]}
    yield {"type": "text-end", "id": text_id}


def status_part(out: dict[str, Any]) -> dict[str, Any]:
    """The honest ``data-status`` payload for one finished run.

    Mirrors the JSON routes field-for-field: what the caller *asked* for
    (``requested_*``) stays separate from what actually answered
    (``provider``/``model``), and every degradation reason the runner
    recorded rides along.
    """
    return {
        "phase": "finished",
        "mode": out.get("mode") or "",
        "retrieval_only": bool(out.get("retrieval_only")),
        "generation_requires_auth": bool(out.get("generation_requires_auth")),
        "provider": out.get("provider") or "",
        "model": out.get("model") or "",
        "requested_provider": out.get("requested_provider") or "",
        "requested_model": out.get("requested_model") or "",
        "requested_api_key": bool(out.get("requested_api_key")),
        "requested_user_provider": bool(out.get("requested_user_provider")),
        "status": out.get("status") or "",
        "outcome": out.get("outcome") or "",
        "turns": out.get("turns"),
        "latency_ms": out.get("latency_ms"),
        "provider_error": out.get("provider_error") or "",
        "loop_error": out.get("loop_error") or "",
        "error": out.get("error") or "",
        "zvs": out.get("zvs"),
        "persisted_run_id": out.get("persisted_run_id"),
    }


def stream_body(out: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The frames derived from one finished run payload.

    ``out`` is what the shared runners return (assistant
    ``run_assistant`` / agent ``run_agent_goal`` as the API serializes
    it). Keys are read defensively — a degraded run still streams what it
    has. The ``data-status`` part reuses the opening part's id so the UI
    message ends with exactly one status part: the truth.
    """
    for tool in out.get("tool_calls") or []:
        yield data_chunk("tool", tool)

    for citation in out.get("citations") or []:
        yield data_chunk("citation", citation)

    for evidence in out.get("evidence") or []:
        yield data_chunk("evidence", evidence)

    if out.get("phases"):
        yield data_chunk("phases", out["phases"])

    if out.get("result") is not None:
        # Learning/orchestra tasks answer with a structured payload, not
        # prose — the part carries it verbatim, nothing invented.
        yield data_chunk("result", out["result"])

    if out.get("run_id") is not None:
        yield data_chunk("run", {"run_id": out["run_id"], "status": out.get("status") or ""})

    yield data_chunk(STATUS_PART, status_part(out), part_id="status")

    answer = str(out.get("answer") or "")
    if answer:
        yield from _text_chunks(answer, new_text_id())
    elif out.get("error") or out.get("provider_error") or out.get("loop_error"):
        yield {
            "type": "error",
            "errorText": str(
                out.get("error") or out.get("provider_error") or out.get("loop_error")
            ),
        }

    yield {"type": "finish-step"}
    yield {"type": "finish"}


def stream_run(
    runner: Callable[[], dict[str, Any]],
    *,
    message_id: str | None = None,
    error_message: str = "The run could not be completed.",
) -> Iterator[dict[str, Any]]:
    """Compose open → (blocking run) → body for one synchronous runner.

    Starlette iterates a sync generator response in its threadpool, so
    the open frames flush immediately while ``runner`` blocks; the run's
    payload then streams out complete. A raise before any payload becomes
    :func:`stream_error` — the stable message only, never the exception
    text (it can carry upstream/provider content).
    """
    yield from stream_open(message_id)
    try:
        out = runner()
    except Exception:
        yield from stream_error(error_message, message_id=message_id)
        return
    yield from stream_body(out)


def stream_queued(
    worker: Callable[[Callable[[dict[str, Any]], None], Callable[[dict[str, Any]], None]], None],
    *,
    message_id: str | None = None,
    error_message: str = "The run could not be completed.",
) -> Iterator[dict[str, Any]]:
    """Stream one run whose progress matters while it is still working.

    ``worker(on_progress, on_done)`` starts the work in whatever thread
    suits the caller: it forwards loop/orchestrator events to
    ``on_progress`` (a chunk dict) and calls ``on_done(payload | None)``
    exactly once when the run finishes (``None`` = failure). Progress
    chunks ride the wire as transient parts; the final payload is framed
    by :func:`stream_body`.

    The generator itself stays sync so FastAPI keeps serving it from the
    threadpool; the queue rendezvous is plain stdlib, no event-loop
    coupling.
    """
    events: queue.Queue[Any] = queue.Queue()

    def on_progress(chunk: dict[str, Any]) -> None:
        events.put(("progress", chunk))

    def on_done(payload: dict[str, Any] | None) -> None:
        events.put(("done", payload))

    thread = threading.Thread(target=worker, args=(on_progress, on_done), daemon=True)
    yield from stream_open(message_id)
    thread.start()

    while True:
        kind, payload = events.get()
        if kind == "progress":
            yield payload
            continue
        break

    if payload is None:
        yield from stream_error(error_message, message_id=message_id)
    else:
        yield from stream_body(payload)
