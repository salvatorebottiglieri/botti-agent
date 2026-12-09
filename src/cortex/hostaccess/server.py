"""The sidecar's HTTP surface: two routes over a Unix socket (or 127.0.0.1 TCP).

`POST /v1/execute` is the whole IPC contract; `GET /v1/health` exists so the
container can tell a dead sidecar from a denied call, and carries no data, so it
needs no token. Every policy outcome is a 200 (including `denied` and
`consent_required`): they are answers the loop must tell apart from `error` and
from a transport failure.
"""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from cortex.hostaccess.policy import PolicyError
from cortex.hostaccess.service import AccessService
from cortex.shared.access import ACCESS_TOOLS, PROTOCOL_VERSION, AccessRequest

_BEARER_PREFIX = "Bearer "


def create_access_app(service: AccessService, token: str) -> FastAPI:
    """Build the two-route app; `token` is the only secret it holds."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def _refuse(status_code: int, reason: str) -> JSONResponse:
        return JSONResponse({"status": "error", "reason": reason}, status_code=status_code)

    def _authorised(authorization: str) -> bool:
        expected = f"{_BEARER_PREFIX}{token}"
        return secrets.compare_digest(
            authorization.encode("utf-8"), expected.encode("utf-8")
        )

    @app.get("/v1/health")
    async def health() -> dict[str, str]:
        # No token: the answer carries no data, and a health probe is the one
        # caller that cannot be trusted with a secret.
        return {"status": "ok"}

    @app.post("/v1/execute")
    async def execute(request: Request) -> JSONResponse:
        if not _authorised(request.headers.get("authorization", "")):
            return _refuse(401, "missing or invalid bearer token")

        try:
            body: Any = await request.json()
        except (ValueError, UnicodeDecodeError):
            return _refuse(422, "the request body is not valid JSON")

        try:
            access_request = AccessRequest.from_dict(body)
        except ValueError as exc:
            return _refuse(422, str(exc))

        if access_request.version != PROTOCOL_VERSION:
            return _refuse(
                422,
                f"unsupported protocol version: {access_request.version} "
                f"(expected {PROTOCOL_VERSION})",
            )
        if access_request.tool not in ACCESS_TOOLS:
            return _refuse(422, f"unknown tool: {access_request.tool}")

        try:
            response = await service.handle(access_request)
        except ValueError as exc:
            return _refuse(422, str(exc))
        except PolicyError as exc:
            # Fail closed: no policy, no authority, nothing executed.
            return _refuse(503, str(exc))

        return JSONResponse(response.to_dict(), status_code=200)

    return app
