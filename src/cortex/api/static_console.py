"""Static serving for the Cortex web console (`/console`).

The console is a Vite build committed under ``src/cortex/api/static/console``
and mounted by :func:`mount_console` from :mod:`cortex.api.main`.  The helper
stays inside ``cortex.api``: it adds no route data, no token and no import
edge outside the module.  Every response carries the pinned
Content-Security-Policy and ``Cache-Control: no-cache``; extension-less GET
requests that accept HTML fall back to ``index.html`` so client routes resolve,
while missing assets (anything with a file extension) answer 404.
"""

from __future__ import annotations

import logging
import mimetypes
import os
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

import anyio
from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

logger = logging.getLogger(__name__)

CONSOLE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'"
)

_CONSOLE_MOUNT = "/console"


def _accepts_html(accept: str | None) -> bool:
    """Whether an Accept header is compatible with an HTML navigation."""
    if not accept:
        return True
    for item in accept.split(","):
        media = item.split(";", 1)[0].strip().lower()
        if media in ("text/html", "text/*", "*/*"):
            return True
    return False


def console_asset_path(asset_dir: Path, path: str) -> Path | None:
    """Resolve *path* inside *asset_dir*, or ``None`` when missing/unsafe.

    - extension-less paths (including ``""`` and ``"."``) fall back to
      ``index.html``;
    - paths with an extension must name an existing file inside *asset_dir*;
    - traversal segments, NUL bytes, symlinks leaving the root and missing
      files answer ``None``.
    """
    raw = unquote(path).replace("\\", "/")
    if "\x00" in raw or raw.startswith("/"):
        return None
    try:
        root = asset_dir.resolve()
    except OSError:
        return None
    parts = [
        part for part in PurePosixPath(raw).parts if part not in ("", "/", ".")
    ]
    if any(part == ".." for part in parts):
        return None
    relative = "/".join(parts)
    suffix = PurePosixPath(relative).suffix if relative else ""
    candidate = root / relative if suffix else root / "index.html"
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not resolved.is_relative_to(root):
        return None
    if not resolved.is_file():
        return None
    return resolved


class ConsoleStaticFiles(StaticFiles):
    """Static files for the console with pinned CSP and SPA fallback."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        method = scope.get("method", "GET")
        if method not in ("GET", "HEAD"):
            return PlainTextResponse("Method Not Allowed", status_code=405)
        accept = Headers(scope=scope).get("accept")
        try:
            asset_dir = self._asset_dir()
            target = await anyio.to_thread.run_sync(
                console_asset_path, asset_dir, path
            )
            if target is None:
                return self._not_found()
            result = os.stat(target)
        except OSError:
            return self._not_found()
        if not _accepts_html(accept) and not PurePosixPath(path or "").suffix:
            # An extension-less client route requested without accepting HTML
            # is not an asset: never serve the shell as JSON/etc.
            return self._not_found()
        media_type, _ = mimetypes.guess_type(target.name)
        headers = {
            "Content-Security-Policy": CONSOLE_CSP,
            "Cache-Control": "no-cache",
        }
        return FileResponse(
            target,
            media_type=media_type,
            headers=headers,
            stat_result=result,
        )

    def _asset_dir(self) -> Path:
        directory = getattr(self, "directory", None)
        if directory is not None:
            return Path(directory)
        return Path(self.all_directories[0])

    @staticmethod
    def _not_found() -> Response:
        return PlainTextResponse("Not Found", status_code=404)


def mount_console(app: FastAPI, static_dir: Path) -> None:
    """Mount the committed console bundle at ``/console`` when it exists."""
    console_dir = Path(static_dir) / "console"
    try:
        exists = console_dir.is_dir()
    except OSError as exc:
        logger.warning("Console directory check failed (%s); skipping mount", exc)
        return
    if not exists:
        return
    app.mount(
        _CONSOLE_MOUNT,
        ConsoleStaticFiles(directory=console_dir, html=True),
        name="console",
    )
