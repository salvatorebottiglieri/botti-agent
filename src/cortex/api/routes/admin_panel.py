"""Admin panel routes (#245-#247): HTML shell, status, statistics and config."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse

from cortex.api.admin_stats import collect_stats
from cortex.api.admin_status import collect_status
from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_app_state, get_db_pool
from cortex.api.schemas import ConfigUpdateRequest
from cortex.config.loader import get_settings, resolve_config_file
from cortex.config.readout import config_snapshot, default_config_path
from cortex.config.writer import ConfigRejected, ConfigWriteFailed, apply_config_changes

if TYPE_CHECKING:
    import asyncpg

router = APIRouter(prefix="/admin", tags=["admin"])

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_PROCESS_STARTED_AT = time.time()


def _config_target() -> Path:
    return resolve_config_file() or default_config_path()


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


@router.get(
    "/stats",
    summary="Admin statistics",
    description="Counts and recent activity for sessions, goals, memory, rules, "
    "minions, traces, the safety store and tokens.",
)
async def admin_stats_route(
    key: str = Depends(get_api_key),
    db_pool: asyncpg.Pool = Depends(get_db_pool),
) -> dict[str, Any]:
    """Return read-only statistics for the admin panel."""
    return await collect_stats(db_pool, get_settings())


@router.get(
    "/config",
    summary="Admin effective configuration",
    description="Effective configuration per section with source, editable and secret flags.",
)
async def admin_config_get(key: str = Depends(get_api_key)) -> dict[str, Any]:
    """Return the effective configuration snapshot."""
    return config_snapshot(
        config_path=_config_target(), process_started_at=_PROCESS_STARTED_AT
    )


@router.put(
    "/config",
    summary="Update allowlisted configuration",
    description="Validate, back up and atomically write allowlisted non-env configuration keys.",
)
async def admin_config_put(
    request: ConfigUpdateRequest,
    key: str = Depends(get_api_key),
) -> dict[str, Any]:
    """Apply allowlisted configuration changes and report restart required."""
    if not request.changes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_request",
                "detail": "changes must be a non-empty mapping of <section>.<key> to value",
            },
        )
    config_path = _config_target()
    settings = get_settings()
    try:
        result = apply_config_changes(
            request.changes,
            config_path=config_path,
            safety_store_dir=settings.safety.store_dir,
        )
    except ConfigRejected as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error": exc.code, "detail": exc.detail},
        ) from exc
    except ConfigWriteFailed as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "write_failed", "detail": str(exc)},
        ) from exc
    return {
        "changed": result["changed"],
        "restart_required": result["restart_required"],
        "config_file": str(config_path),
        "backup": result["backup"],
        "values": result["values"],
    }
