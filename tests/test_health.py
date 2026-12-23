"""The liveness route and the Docker probe that uses it.

The probe used to GET /mcp. Each of those opened an MCP transport session, which
mcp 2.1.1 never closed: about 80 MB a day at one probe every 30 seconds.
mcp 2.3.0 discards such a session as soon as it is refused, so these tests count
sessions CREATED, from the SDK's log line, and not sessions still open.
"""

import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import AsyncMock, patch

import pytest
from starlette.testclient import TestClient

from strava_mcp_vault import healthcheck
from strava_mcp_vault.server import build_app

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(monkeypatch):
    """The real app with auth on. _startup() is stubbed: it wants Strava credentials."""
    monkeypatch.setenv("MCP_AUTH_TOKEN", TOKEN)
    with patch("strava_mcp_vault.server._startup", AsyncMock()), TestClient(build_app()) as c:
        yield c


@pytest.fixture
def sessions_created(caplog):
    caplog.set_level(logging.INFO, logger="mcp.server.streamable_http_manager")
    return lambda: sum("Created new transport" in r.getMessage() for r in caplog.records)


def test_health_probes_create_no_sessions(client, sessions_created):
    for _ in range(25):
        assert client.get("/health").status_code == 200
    assert sessions_created() == 0


def test_bare_get_on_mcp_creates_a_session(client, sessions_created):
    """Control: proves the count above can see the leak it guards against."""
    client.get("/mcp", headers=AUTH)
    assert sessions_created() == 1


def test_health_needs_no_token_and_returns_no_data(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.content == b""


@pytest.mark.parametrize(
    "path",
    ["/mcp", "/", "/health/", "/healthz", "/health/mcp", "/mcp/health", "//health", "/HEALTH"],
)
def test_every_other_path_still_needs_the_token(client, path):
    # A full URL, so "//health" is sent as a path and not read as a host.
    response = client.get(f"http://testserver{path}", follow_redirects=False)
    assert response.status_code == 401


def test_mcp_post_still_needs_the_token(client, sessions_created):
    assert client.post("/mcp", json={}).status_code == 401
    assert sessions_created() == 0


@pytest.fixture
def stub_server(monkeypatch):
    """A local HTTP server that answers with a chosen status and records requests."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        status = 200

        def do_GET(self):  # noqa: N802
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(self.status)
            self.end_headers()

        def log_message(self, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    monkeypatch.setenv("STRAVA_MCP_PORT", str(server.server_port))
    monkeypatch.setenv("MCP_AUTH_TOKEN", TOKEN)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield Handler, seen
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(
    ("status", "expected"),
    [(200, 0), (204, 1), (401, 1), (404, 1), (406, 1), (500, 1), (503, 1)],
)
def test_probe_accepts_only_200_from_health(stub_server, status, expected):
    handler, seen = stub_server
    handler.status = status
    assert healthcheck.check() == expected
    assert seen == [("/health", None)]  # the right path, and no token sent


def test_probe_fails_when_nothing_listens(monkeypatch):
    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        port = server.server_port
    monkeypatch.setenv("STRAVA_MCP_PORT", str(port))
    assert healthcheck.check() == 1
