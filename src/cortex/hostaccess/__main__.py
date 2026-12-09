"""`cortex-host-access`: the host process's argv and startup.

The sidecar starts even without a policy file (it answers 503, fail closed) and
without a token file (it creates one, mode 0600, and logs the path — never the
token). The policy is host-owned and never mounted into the container.
"""

from __future__ import annotations

import argparse
import logging
import os
import secrets
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from cortex.hostaccess.audit import AuditLog
from cortex.hostaccess.server import create_access_app
from cortex.hostaccess.service import AccessService
from cortex.tools import FileReadTool, FileWriteTool, GrepTool, ShellTool

logger = logging.getLogger(__name__)

DEFAULT_PORT = 8787
AUDIT_DISABLED = "-"


def _default_socket_path() -> Path:
    """`$XDG_RUNTIME_DIR/cortex/access.sock`, else `~/.run/cortex/access.sock`."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(runtime) if runtime else Path.home() / ".run"
    return base / "cortex" / "access.sock"


def _default_audit_path() -> Path:
    """`$XDG_STATE_HOME/cortex/access-audit.jsonl`, else `~/.local/state/cortex/...`.

    The trail is the host's evidence about what the container asked for, so it
    lives outside the user data directory: `~/.local/share/cortex` is the safety
    store, bind-mounted read-write into the container (ADR-0021), and a trail
    the untrusted side can read or rewrite is not evidence. State is also the
    right XDG category for a machine-local log.
    """
    state = os.environ.get("XDG_STATE_HOME")
    base = Path(state) if state else Path.home() / ".local" / "state"
    return base / "cortex" / "access-audit.jsonl"


def build_parser() -> argparse.ArgumentParser:
    """The CLI, so the defaults are testable without starting a server."""
    config_home = Path.home() / ".config" / "cortex"

    parser = argparse.ArgumentParser(
        prog="cortex-host-access",
        description="Execute Cortex's filesystem tools on the host behind a deny-by-default policy.",
    )
    parser.add_argument(
        "--socket",
        default=str(_default_socket_path()),
        help="Unix socket to serve on (default: $XDG_RUNTIME_DIR/cortex/access.sock)",
    )
    parser.add_argument(
        "--tcp",
        action="store_true",
        help="serve on 127.0.0.1:--port instead of a Unix socket",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="TCP port (default: 8787)")
    parser.add_argument(
        "--policy",
        default=str(config_home / "access-policy.yaml"),
        help="host-owned policy file (default: ~/.config/cortex/access-policy.yaml)",
    )
    parser.add_argument(
        "--audit",
        default=str(_default_audit_path()),
        help=(
            "JSONL audit trail, or `-` to disable it "
            "(default: $XDG_STATE_HOME/cortex/access-audit.jsonl)"
        ),
    )
    parser.add_argument(
        "--token-file",
        default=str(config_home / "access-token"),
        help="bearer token file, created on first start (default: ~/.config/cortex/access-token)",
    )
    return parser


def _read_or_create_token(path: Path) -> str:
    """Read the shared token, creating it (mode 0600) when the file is missing."""
    try:
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        token = secrets.token_hex(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            # Another start won the race: read what it wrote.
            return _read_or_create_token(path)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        logger.info("created the host access token at %s", path)
        return token

    if not token:
        raise RuntimeError(f"the token file is empty: {path}")
    return token


def _remove_stale_socket(path: Path) -> None:
    """Delete the socket a previous crash left behind, before binding."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if not path.is_socket():
            if path.exists():
                logger.warning("%s exists and is not a socket; leaving it alone", path)
            return
        path.unlink()
    except OSError as exc:
        logger.warning("could not remove the stale socket %s: %s", path, exc)


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the argv, build the host tools and serve until a clean shutdown."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    token_path = Path(args.token_file).expanduser()
    try:
        token = _read_or_create_token(token_path)
    except (OSError, RuntimeError) as exc:
        logger.error("could not load the host access token: %s", exc)
        return 1

    audit_path = None if args.audit == AUDIT_DISABLED else Path(args.audit).expanduser()
    tools = {
        tool.name: tool
        for tool in (FileReadTool(), FileWriteTool(), GrepTool(), ShellTool())
    }
    service = AccessService(Path(args.policy).expanduser(), tools, AuditLog(audit_path))
    app = create_access_app(service, token)

    if args.tcp:
        # The address is pinned by the spec; only the port is an option.
        config = uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="info")
    else:
        socket_path = Path(args.socket).expanduser()
        _remove_stale_socket(socket_path)
        config = uvicorn.Config(app, uds=str(socket_path), log_level="info")

    uvicorn.Server(config).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
