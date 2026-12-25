"""One-port local studio proxy — off by default, Vite HTML + HMR when enabled."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from zolai.api.server import create_app
from zolai.api.studio_dev import is_studio_frontend_path, studio_dev_enabled


class _ViteStub(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/@vite/client"):
            body = b"export const hmr = true;\n"
            ctype = "text/javascript"
        elif self.path.startswith("/src/"):
            body = b"export default 1;\n"
            ctype = "text/javascript"
        else:
            body = (
                b"<!doctype html><title>Zolai Explorer</title>"
                b'<script type="module" src="/@vite/client"></script>'
            )
            ctype = "text/html"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A003
        return


@pytest.fixture
def vite_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ViteStub)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_studio_dev_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ZOLAI_STUDIO_DEV_URL", raising=False)
    assert studio_dev_enabled() is False
    body = TestClient(create_app()).get("/")
    assert body.status_code == 200
    # Default remains the desktop frontend or the JSON fallback — never the stub.
    assert b"Zolai Explorer" not in body.content


def test_studio_frontend_path_keeps_api_mounts_on_the_api() -> None:
    assert is_studio_frontend_path("/") is True
    assert is_studio_frontend_path("/@vite/client") is True
    assert is_studio_frontend_path("/src/main.tsx") is True
    assert is_studio_frontend_path("/word/pasian") is True
    assert is_studio_frontend_path("/analyze") is True
    assert is_studio_frontend_path("/tts") is True
    assert is_studio_frontend_path("/dictionary") is True
    assert is_studio_frontend_path("/settings") is True
    assert is_studio_frontend_path("/review") is True
    assert is_studio_frontend_path("/health") is False
    assert is_studio_frontend_path("/api/v1/knowledge/statistics") is False
    assert is_studio_frontend_path("/review/") is False
    assert is_studio_frontend_path("/settings/provider") is False


def test_one_port_serves_vite_html_and_keeps_health(
    vite_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZOLAI_STUDIO_DEV_URL", vite_url)
    client = TestClient(create_app())

    root = client.get("/")
    assert root.status_code == 200, root.text
    assert b"Zolai Explorer" in root.content
    assert b"/@vite/client" in root.content
    assert "unsafe-inline" in root.headers.get("content-security-policy", "")

    hmr_client = client.get("/@vite/client")
    assert hmr_client.status_code == 200, hmr_client.text
    assert b"hmr" in hmr_client.content

    health = client.get("/health")
    assert health.status_code == 200, health.text
    assert health.json()["status"] == "ok"
    assert health.headers.get("content-security-policy") == "default-src 'self'"

    analyze = client.get("/analyze")
    assert analyze.status_code == 200, analyze.text
    assert b"Zolai Explorer" in analyze.content
    assert "unsafe-inline" in analyze.headers.get("content-security-policy", "")

    settings_html = client.get("/settings", headers={"Accept": "text/html"})
    assert settings_html.status_code == 200, settings_html.text
    assert b"Zolai Explorer" in settings_html.content
    assert "unsafe-inline" in settings_html.headers.get("content-security-policy", "")

    settings_json = client.get("/settings", headers={"Accept": "application/json"})
    assert settings_json.status_code == 200, settings_json.text
    assert settings_json.headers.get("content-type", "").startswith("application/json")

    review_html = client.get("/review", headers={"Accept": "text/html"})
    assert review_html.status_code == 200, review_html.text
    assert b"Zolai Explorer" in review_html.content
