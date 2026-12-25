"""Local-only reverse proxy so the Studio Vite server shares the API port.

When ``ZOLAI_STUDIO_DEV_URL`` is set (for example ``http://127.0.0.1:5173``),
unmatched browser routes and the Vite HMR websocket are forwarded to that
dev server. Production stays unchanged: the env var is unset, and the API
vhost still does not embed the studio.

The proxy is intentionally opt-in. Catch-all forwarding is safe only because
FastAPI routes are registered first — ``/api``, ``/health``, ``/docs`` and the
legacy unversioned handlers keep answering themselves.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any
from urllib.parse import urlparse, urlunparse

import aiohttp
import httpx
from fastapi import Request, WebSocket
from fastapi.responses import Response, StreamingResponse
from starlette.websockets import WebSocketDisconnect

#: Hop-by-hop headers must not be forwarded (RFC 9110 §7.6.1).
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "content-encoding",
    }
)

#: Vite injects inline module scripts in development, so the API's
#: ``default-src 'self'`` policy would blank the page. This policy is applied
#: only to studio-dev responses on a loopback serve port.
STUDIO_DEV_CSP = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self'; "
    "connect-src 'self' ws: wss:; "
    "media-src 'self' blob:"
)

_VITE_PREFIXES = (
    "/@",
    "/src/",
    "/node_modules/",
    "/wordlists/",
)
_VITE_EXACT = frozenset(
    {
        "/",
        "/index.html",
        "/favicon.svg",
        "/logo.png",
        "/og.png",
        "/robots.txt",
        "/icon.png",
    }
)

_API_PREFIXES = (
    "/api/",
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/metrics",
    "/mcp",
    "/.well-known/",
    "/review",
    "/desktop",
    "/tts",
    "/settings",
    "/providers",
    "/chat",
    "/crawl",
    "/clean",
    "/analyze",
    "/stats",
    "/train",
    "/dictionary",
    "/bible",
    "/monitor",
    "/knowledge",
)


def studio_dev_url() -> str:
    """Return the Vite origin, or ``''`` when the one-port proxy is off."""
    return os.environ.get("ZOLAI_STUDIO_DEV_URL", "").strip().rstrip("/")


def studio_dev_enabled() -> bool:
    return bool(studio_dev_url())


#: Studio document routes. Several of these share a prefix with an unversioned
#: API mount (`/settings`, `/review`, `/tts`, `/analyze`, `/dictionary`), so CSP
#: and auth cannot treat those prefixes as API-only while the one-port proxy is on.
_STUDIO_SPA_EXACT = frozenset(
    {
        "/",
        "/login",
        "/word",
        "/analyze",
        "/search",
        "/rag",
        "/assistant",
        "/playground",
        "/agent",
        "/orchestra",
        "/data",
        "/links",
        "/review",
        "/dictionary",
        "/sentences",
        "/pos",
        "/contribute",
        "/requests",
        "/tts",
        "/stt",
        "/ipa",
        "/telegram",
        "/settings",
        "/admin",
    }
)
_STUDIO_SPA_PREFIXES = ("/word/", "/telegram/")

#: Browser navigations to these exact paths would otherwise hit a JSON handler.
_STUDIO_SPA_HTML_OVERRIDES = frozenset({"/settings", "/review"})


def is_studio_spa_path(path: str) -> bool:
    """True for a Studio client route, including `/word/:headword`."""
    if path in _STUDIO_SPA_EXACT:
        return True
    return path.startswith(_STUDIO_SPA_PREFIXES)


def is_studio_frontend_path(path: str) -> bool:
    """True for Vite internals and studio document routes.

    Used for CSP and auth exemptions. API prefixes stay on the API policy
    even when the studio proxy is enabled, except Studio routes that share
    those prefixes.
    """
    if not path:
        return False
    if path in _VITE_EXACT or path.startswith(_VITE_PREFIXES):
        return True
    if is_studio_spa_path(path):
        return True
    return not path.startswith(_API_PREFIXES)


def wants_html(headers: Any) -> bool:
    """True when the caller is a browser document navigation."""
    accept = ""
    if hasattr(headers, "get"):
        accept = str(headers.get("accept") or headers.get("Accept") or "")
    return "text/html" in accept.lower()


class StudioDevHtmlMiddleware:
    """Serve the Studio SPA for HTML navigations that collide with API GETs.

    ``GET /settings`` and ``GET /review`` are real API handlers. A browser
    opening those Studio URLs sends ``Accept: text/html`` and must receive
    Vite, while a JSON client keeps the API response. ``GET /review/`` stays
    on the server-rendered queue.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if (
            scope.get("type") == "http"
            and studio_dev_enabled()
            and scope.get("method") in {"GET", "HEAD"}
            and str(scope.get("path") or "") in _STUDIO_SPA_HTML_OVERRIDES
            and wants_html({k.decode(): v.decode() for k, v in scope.get("headers") or []})
        ):
            request = Request(scope, receive)
            response = await proxy_studio_http(request)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _forward_headers(headers: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in headers.items():
        if key.lower() in _HOP_BY_HOP:
            continue
        out[key] = value
    # Ask Vite for an uncompressed body so httpx/Starlette do not double-decode.
    out["accept-encoding"] = "identity"
    return out


def _response_headers(headers: httpx.Headers) -> dict[str, str]:
    return {key: value for key, value in headers.items() if key.lower() not in _HOP_BY_HOP}


async def proxy_studio_http(request: Request) -> Response:
    """Forward one HTTP request to the Vite dev server."""
    base = studio_dev_url()
    if not base:
        return Response(
            status_code=404,
            content=b'{"detail":"Not found"}',
            media_type="application/json",
        )

    url = f"{base}{request.url.path}"
    if request.url.query:
        url = f"{url}?{request.url.query}"

    timeout = httpx.Timeout(30.0, read=60.0)
    client = httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    try:
        upstream = await client.send(
            client.build_request(
                request.method,
                url,
                headers=_forward_headers(request.headers),
                content=await request.body(),
            ),
            stream=True,
        )
    except httpx.HTTPError:
        await client.aclose()
        return Response(
            status_code=502,
            content=b'{"detail":"Studio dev server is not reachable"}',
            media_type="application/json",
        )

    async def body():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        body(),
        status_code=upstream.status_code,
        headers=_response_headers(upstream.headers),
        media_type=upstream.headers.get("content-type"),
    )


def _vite_ws_url(websocket: WebSocket) -> str:
    parsed = urlparse(studio_dev_url())
    scheme = "wss" if parsed.scheme == "https" else "ws"
    path = websocket.url.path or "/"
    query = websocket.url.query
    return urlunparse((scheme, parsed.netloc, path, "", query, ""))


async def proxy_studio_websocket(websocket: WebSocket) -> None:
    """Relay the Vite HMR websocket through the API serve port."""
    if not studio_dev_enabled():
        await websocket.close(code=1008)
        return

    requested = websocket.headers.get("sec-websocket-protocol", "")
    protocols = [item.strip() for item in requested.split(",") if item.strip()]
    await websocket.accept(subprotocol=protocols[0] if protocols else None)

    timeout = aiohttp.ClientTimeout(total=None, sock_connect=10)
    session = aiohttp.ClientSession(timeout=timeout)
    try:
        async with session.ws_connect(
            _vite_ws_url(websocket),
            protocols=protocols or None,
            headers={"Origin": studio_dev_url()},
        ) as upstream:

            async def client_to_vite() -> None:
                try:
                    while True:
                        message = await websocket.receive()
                        if message["type"] == "websocket.disconnect":
                            await upstream.close()
                            return
                        if message.get("text") is not None:
                            await upstream.send_str(message["text"])
                        elif message.get("bytes") is not None:
                            await upstream.send_bytes(message["bytes"])
                except WebSocketDisconnect:
                    await upstream.close()

            async def vite_to_client() -> None:
                async for message in upstream:
                    if message.type == aiohttp.WSMsgType.TEXT:
                        await websocket.send_text(message.data)
                    elif message.type == aiohttp.WSMsgType.BINARY:
                        await websocket.send_bytes(message.data)
                    elif message.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR}:
                        break

            await asyncio.wait(
                {
                    asyncio.create_task(client_to_vite()),
                    asyncio.create_task(vite_to_client()),
                },
                return_when=asyncio.FIRST_COMPLETED,
            )
    except aiohttp.ClientError:
        await websocket.close(code=1011)
    finally:
        await session.close()
