"""The `cortex-host-access` argv: defaults follow XDG and `$HOME`, nothing more.

`build_parser` is a plain function so the defaults are testable without
starting a server (and without uvicorn's event loop).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cortex.hostaccess.__main__ import build_parser


def test_defaults_follow_xdg_and_home(monkeypatch, tmp_path: Path):
    """The runtime socket lives under `$XDG_RUNTIME_DIR` when the session sets it."""
    runtime = tmp_path / "runtime"
    home = tmp_path / "home"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("HOME", str(home))

    args = build_parser().parse_args([])

    assert Path(args.socket) == runtime / "cortex" / "access.sock"
    assert Path(args.policy) == home / ".config" / "cortex" / "access-policy.yaml"
    assert Path(args.audit) == home / ".local" / "share" / "cortex" / "access-audit.jsonl"
    assert Path(args.token_file) == home / ".config" / "cortex" / "access-token"
    assert args.tcp is False
    assert args.port == 8787


def test_the_tcp_address_is_pinned(monkeypatch, tmp_path: Path):
    """The fallback binds the loopback address; `--host` is not an option at all."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))

    args = build_parser().parse_args(["--tcp", "--port", "9000"])

    assert args.tcp is True
    assert args.port == 9000
    assert not hasattr(args, "host")

    with pytest.raises(SystemExit):
        build_parser().parse_args(["--host", "0.0.0.0"])


def test_the_socket_falls_back_to_the_home_run_directory(monkeypatch, tmp_path: Path):
    """Without an XDG runtime directory the socket goes to `~/.run/cortex`."""
    home = tmp_path / "home"
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("HOME", str(home))

    args = build_parser().parse_args([])

    assert Path(args.socket) == home / ".run" / "cortex" / "access.sock"


def test_the_audit_dash_means_disabled(monkeypatch, tmp_path: Path):
    """`--audit -` is the literal that disables the trail."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))

    args = build_parser().parse_args(["--audit", "-", "--tcp", "--port", "9000"])

    assert args.audit == "-"
    assert args.tcp is True
    assert args.port == 9000
