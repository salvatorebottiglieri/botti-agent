"""The sidecar's HTTP surface: two routes, a bearer token, a Unix socket.

A real socket round trip proves the transport httpx and uvicorn actually speak
(design premise: `httpx.AsyncHTTPTransport(uds=…)`). The ASGI tests pin the
status mapping: 401, 422, 503, and every policy outcome as 200.
"""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from cortex.hostaccess.audit import AuditLog
from cortex.hostaccess.server import create_access_app
from cortex.hostaccess.service import AccessService
from cortex.tools.interfaces import Tool, ToolResult

TOKEN = "0" * 64


class FakeTool(Tool):
    """A `Tool` that answers with a fixed output and counts its calls."""

    def __init__(self, name: str, *, output: str = "fake-output") -> None:
        self._name = name
        self._output = output
        self.calls: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return f"fake {self._name}"

    async def execute(self, arguments: dict[str, Any]) -> ToolResult:
        self.calls.append(dict(arguments))
        return ToolResult(
            tool_call_id="",
            tool_name=self._name,
            success=True,
            output=self._output,
            execution_time_ms=2.0,
        )


def _policy(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "notes.txt").write_text("hello")
    path = tmp_path / "policy.yaml"
    path.write_text(
        f"""version: 1
roots:
  - path: {root}
shell_allowlist: [ls]
require_consent: [delete, shell-other]
"""
    )
    return path


def _app(
    tmp_path: Path, *, policy_path: Path | None = None, tools: dict[str, FakeTool] | None = None
) -> FastAPI:
    if policy_path is None:
        policy_path = _policy(tmp_path)
    if tools is None:
        tools = {name: FakeTool(name) for name in ("file_read", "file_write", "grep", "shell")}
    service = AccessService(policy_path, tools, AuditLog(None))
    return create_access_app(service, TOKEN)


def _payload(tool: str = "file_read", **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "version": 1,
        "session_id": "session-1",
        "tool": tool,
        "call_id": "call-1",
        "args": {},
        "consent": None,
    }
    payload.update(overrides)
    return payload


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://sidecar",
        timeout=2.0,
    )


def _auth(token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_health_needs_no_token(tmp_path: Path):
    """Health carries no data, so it is the one anonymous route."""
    async with _client(_app(tmp_path)) as client:
        response = await client.get("/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, _auth("wrong-token")])
async def test_missing_or_wrong_token_is_401(tmp_path: Path, headers):
    """The bearer token is the only secret: absent or wrong is a transport failure."""
    async with _client(_app(tmp_path)) as client:
        response = await client.post("/v1/execute", json=_payload(), headers=headers)

    assert response.status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        _payload(tool="web_search"),
        _payload(version=2),
        {"tool": "file_read"},
        {"version": 1, "session_id": "s", "tool": "file_read", "call_id": "c", "args": []},
        {"version": 1, "session_id": "s", "tool": "file_read", "call_id": "c", "consent": {"x": 1}},
    ],
)
async def test_a_malformed_envelope_or_unknown_tool_is_422(tmp_path: Path, body):
    """An envelope the contract does not describe never reaches the policy."""
    async with _client(_app(tmp_path)) as client:
        response = await client.post("/v1/execute", json=body, headers=_auth())

    assert response.status_code == 422


async def test_a_body_that_is_not_json_is_422(tmp_path: Path):
    """Garbage bytes are a client error, not a 500."""
    async with _client(_app(tmp_path)) as client:
        response = await client.post(
            "/v1/execute", content=b"{not json", headers=_auth()
        )

    assert response.status_code == 422


async def test_a_missing_policy_is_503(tmp_path: Path):
    """Fail closed: with no policy file nothing executes and the client is told."""
    app = _app(tmp_path, policy_path=tmp_path / "absent.yaml")

    async with _client(app) as client:
        response = await client.post("/v1/execute", json=_payload(), headers=_auth())

    assert response.status_code == 503
    assert response.json()["status"] == "error"


async def test_a_denied_call_is_200_with_a_denied_body(tmp_path: Path):
    """`denied` is an answer, not a transport failure."""
    app = _app(tmp_path)

    async with _client(app) as client:
        response = await client.post(
            "/v1/execute",
            json=_payload(tool="file_read", args={"path": "/etc/passwd"}),
            headers=_auth(),
        )

    assert response.status_code == 200
    assert response.json()["status"] == "denied"


async def test_a_consent_required_call_is_200_with_a_consent_body(tmp_path: Path):
    """`consent_required` must reach the loop as an answer it can halt on."""
    app = _app(tmp_path)

    async with _client(app) as client:
        response = await client.post(
            "/v1/execute",
            json=_payload(tool="shell", args={"command": "curl https://example.com"}),
            headers=_auth(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "consent_required"
    assert body["reason"]


async def test_an_allowed_call_is_200_ok(tmp_path: Path):
    """The happy path: the envelope in, the tool's output in the envelope out."""
    root = tmp_path / "project"
    app = _app(tmp_path)

    async with _client(app) as client:
        response = await client.post(
            "/v1/execute",
            json=_payload(tool="file_read", args={"path": str(root / "notes.txt")}),
            headers=_auth(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["output"] == "fake-output"
    assert body["execution_time_ms"] == 2.0


def test_the_surface_is_exactly_two_routes(tmp_path: Path):
    """No docs, no CORS, no extra route: the exposed surface is the contract."""
    app = _app(tmp_path)

    paths = {route.path for route in app.routes if getattr(route, "path", None)}

    assert paths == {"/v1/health", "/v1/execute"}


def test_a_real_unix_socket_round_trip(tmp_path: Path):
    """uvicorn on a Unix socket and httpx over it agree on the envelope."""
    root = tmp_path / "project"
    app = _app(tmp_path)
    socket_path = tmp_path / "access.sock"
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            uds=str(socket_path),
            log_level="error",
            lifespan="off",
            loop="asyncio",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5.0
        while not socket_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert socket_path.exists(), "the sidecar never bound its socket"

        async def round_trip() -> tuple[httpx.Response, httpx.Response]:
            transport = httpx.AsyncHTTPTransport(uds=str(socket_path))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://sidecar", timeout=2.0
            ) as client:
                health = await client.get("/v1/health")
                executed = await client.post(
                    "/v1/execute",
                    json=_payload(tool="file_read", args={"path": str(root / "notes.txt")}),
                    headers=_auth(),
                )
                return health, executed

        health, executed = asyncio.run(round_trip())

        assert (health.status_code, health.json()) == (200, {"status": "ok"})
        assert executed.status_code == 200
        assert executed.json()["status"] == "ok"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        assert not thread.is_alive()
