"""Admin panel routes (#245): the HTML shell and the system status JSON."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse

from cortex.api.admin_status import collect_status
from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_app_state
from cortex.config.loader import get_settings

router = APIRouter(prefix="/admin", tags=["admin"])

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_PROCESS_STARTED_AT = time.time()


@router.get(
    "",
    summary="Admin panel page",
    description="Serves the self-contained admin page shell (no data, no auth).",
)
async def admin_page() -> FileResponse:
    """Return the static admin HTML shell."""
    page = _STATIC_DIR / "admin.html"
    if not page.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "detail": "admin page not found"},
        )
    return FileResponse(page, media_type="text/html")


@router.get(
    "/status",
    summary="Admin system status",
    description="Per-subsystem runtime status and detail.",
)
async def admin_status_route(
    key: str = Depends(get_api_key),
    state: dict[str, Any] = Depends(get_app_state),
) -> dict[str, Any]:
    """Return the collected status of every subsystem."""
    return await collect_status(
        state, get_settings(), process_started_at=_PROCESS_STARTED_AT
    )
