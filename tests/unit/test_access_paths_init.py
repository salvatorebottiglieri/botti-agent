"""The one-shot that prepares the host access paths (#225, ADR-0029).

`docker/access-paths.sh` is the deployment's half of the token contract: it
hands both host paths to the app user and leaves a real token where Docker
would otherwise leave a directory. The tests run the shipped script with the
system `sh` — the same interpreter the compose service names — against a
throwaway home, so what they pin is the filesystem an operator relies on, not
the script's internals.

The other generator is the sidecar (`_read_or_create_token`, mode 0600,
`O_EXCL`); the round-trip test is what keeps the two honest. Neither may rotate
a token the other already wrote: a running sidecar and the app must keep
agreeing, and the file is the whole agreement.
"""

from __future__ import annotations

import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path

from cortex.hostaccess.__main__ import _read_or_create_token
from cortex.tools.access_client import read_token

ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "docker" / "access-paths.sh"

#: What the script writes: 32 random bytes, hex, one line.
TOKEN_SHAPE = re.compile(r"^[0-9a-f]{64}$")


def _run(config: Path, runtime: Path) -> subprocess.CompletedProcess[str]:
    """Run the shipped script as the current user, whose $(id -u)/$(id -g) it falls back to."""
    return subprocess.run(
        ["sh", str(SCRIPT), str(config), str(runtime)],
        capture_output=True,
        text=True,
    )


def _owner(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_uid, info.st_gid


def test_the_init_leaves_a_token_file_mode_0600(tmp_path: Path) -> None:
    """A fresh host gets both paths, owned by the app user, and a 0600 token."""
    config = tmp_path / "config"
    runtime = tmp_path / "run"

    result = _run(config, runtime)

    assert result.returncode == 0, result.stderr
    token = config / "access-token"
    assert token.is_file(), f"{token} is not a regular file"
    assert stat.S_IMODE(token.stat().st_mode) == 0o600, stat.S_IMODE(token.stat().st_mode)
    assert _owner(token) == (os.getuid(), os.getgid()), _owner(token)

    text = token.read_text(encoding="utf-8")
    assert TOKEN_SHAPE.match(text.strip()), text
    assert text.count("\n") == 1, f"the token is not one line: {text!r}"

    for path in (config, runtime):
        assert path.is_dir(), f"{path} is not a directory"
        assert _owner(path) == (os.getuid(), os.getgid()), (path, _owner(path))


def test_an_empty_directory_is_replaced_by_the_file(tmp_path: Path) -> None:
    """#216's artifact — an empty directory where the token belongs — is removed."""
    config = tmp_path / "config"
    (config / "access-token").mkdir(parents=True)

    result = _run(config, tmp_path / "run")

    assert result.returncode == 0, result.stderr
    assert (config / "access-token").is_file(), "the empty directory survived the init"


def test_a_directory_with_content_is_left_alone(tmp_path: Path) -> None:
    """A directory that holds something is a human's decision; nothing is deleted."""
    config = tmp_path / "config"
    kept = config / "access-token" / "keep-me"
    kept.parent.mkdir(parents=True)
    kept.write_text("precious\n", encoding="utf-8")

    result = _run(config, tmp_path / "run")

    assert result.returncode != 0, "the init walked over a directory that was not empty"
    assert (config / "access-token").is_dir(), "the directory was deleted"
    assert kept.read_text(encoding="utf-8") == "precious\n", "the contents were touched"
    assert "access-token" in result.stderr, (
        f"the refusal does not name the path it stopped on: {result.stderr!r}"
    )


def test_an_existing_token_is_repaired_not_rotated(tmp_path: Path) -> None:
    """A 0644 token is a broken deployment; the bytes stay, the mode is repaired."""
    config = tmp_path / "config"
    token = config / "access-token"
    config.mkdir(parents=True)
    known = "a" * 64
    token.write_text(known + "\n", encoding="utf-8")
    token.chmod(0o644)

    result = _run(config, tmp_path / "run")

    assert result.returncode == 0, result.stderr
    assert token.read_text(encoding="utf-8") == known + "\n", "a re-run rotated the token"
    assert stat.S_IMODE(token.stat().st_mode) == 0o600, stat.S_IMODE(token.stat().st_mode)


def test_an_empty_token_file_is_replaced(tmp_path: Path) -> None:
    """An empty file is not a live secret: it is a broken token, so it is rewritten."""
    config = tmp_path / "config"
    token = config / "access-token"
    config.mkdir(parents=True)
    token.write_bytes(b"")

    result = _run(config, tmp_path / "run")

    assert result.returncode == 0, result.stderr
    text = token.read_text(encoding="utf-8")
    assert re.fullmatch(r"[0-9a-f]{64}\n?", text), f"the empty token was kept: {text!r}"
    assert stat.S_IMODE(token.stat().st_mode) == 0o600, stat.S_IMODE(token.stat().st_mode)


def test_an_interrupted_run_never_leaves_a_half_written_token(tmp_path: Path) -> None:
    """A write killed mid-flight leaves the token absent, never truncated.

    The fake `od` writes one fragment and then blocks, so the shell sits inside
    the write window with the scratch file open. `SIGKILL` to the whole process
    group is uncatchable: the EXIT trap never runs, so what survives is the
    scratch file — the token is either absent or whole, never half-written. The
    next run then converges without a manual cleanup.
    """
    config = tmp_path / "config"
    runtime = tmp_path / "run"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake_od = bindir / "od"
    fake_od.write_text("#!/bin/sh\nprintf 'ab'\nsleep 30\n", encoding="utf-8")
    fake_od.chmod(0o755)

    proc = subprocess.Popen(
        ["sh", str(SCRIPT), str(config), str(runtime)],
        env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"},
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 5.0
        scratch: list[Path] = []
        while time.monotonic() < deadline and proc.poll() is None:
            scratch = list(config.glob("access-token.tmp.*"))
            if scratch:
                break
            time.sleep(0.01)
        if not scratch:
            raise AssertionError(
                "the run never reached the write window: no access-token.tmp.* "
                f"under {config} (exit={proc.poll()})"
            )

        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)

    assert not (config / "access-token").exists(), (
        "a killed write left a half-written token in place"
    )

    again = _run(config, runtime)
    assert again.returncode == 0, again.stderr
    text = (config / "access-token").read_text(encoding="utf-8")
    assert TOKEN_SHAPE.match(text.strip()), text
    assert text.count("\n") == 1, f"the token is not one line: {text!r}"


def test_a_second_run_keeps_the_token(tmp_path: Path) -> None:
    """Idempotence: a re-run never rotates a secret a live sidecar is serving."""
    config = tmp_path / "config"
    runtime = tmp_path / "run"

    first = _run(config, runtime)
    token = (config / "access-token").read_bytes()
    second = _run(config, runtime)

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert (config / "access-token").read_bytes() == token, "a re-run rotated the token"


def test_the_sidecar_reads_the_init_token(tmp_path: Path) -> None:
    """One contract, two generators: the sidecar accepts what the init wrote."""
    config = tmp_path / "config"
    result = _run(config, tmp_path / "run")

    assert result.returncode == 0, result.stderr
    path = config / "access-token"
    written = path.read_text(encoding="utf-8")

    assert _read_or_create_token(path) == written.strip()
    assert read_token(path) == written.strip()
    assert path.read_text(encoding="utf-8") == written, "a reader rewrote the init's token"
