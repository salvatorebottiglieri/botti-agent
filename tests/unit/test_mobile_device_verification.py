"""Tests for the mobile device verification package (#254 / #268).

These run in CI's unit scope: no Android device, no Flutter toolchain and no
network are required. The `preflight` tests put a recording `flutter` stub on
PATH; the `live --fixture` test boots the real FastAPI app in-process on an
ephemeral loopback port and drives the HTTP/SSE contract.
"""

from __future__ import annotations

import hashlib
import os
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tests" / "app" / "demo" / "mobile-device-verification.sh"
CHECKLIST = ROOT / "docs" / "verification" / "mobile-device-verification.md"
MODEL = ROOT / "docs" / "models" / "mobile-device-verification.md"

COMMON_CHECKS = [
    "GET /health (no token) -> 200 components + version",
    "GET /sessions?limit=20 (no token) -> 401",
    "GET /sessions?limit=20 (with token) -> 200",
    "POST /sessions -> id",
    "POST /sessions/{id}/resume -> 200",
    "POST /chat/stream -> SSE framing + done fields",
    "GET /sessions/{id}?limit=50 -> 200 messages list",
    "POST /sessions/{id}/end -> state ended",
    "POST /goals (mobile-verify-) -> id",
    "GET /goals/{id} poll -> terminal status",
    "POST /sessions/{id}/resume after end -> 404 (terminal)",
]

MATRIX_CHECKS = [
    "matrix: text turn -> thinking/text then done",
    "matrix: tool turn -> tool_start + tool_done same call id",
    "matrix: consent options == CONSENT_OPTIONS",
    'matrix: consent answer "approve"',
    'matrix: consent answer "approve for this session"',
    'matrix: consent answer "deny"',
    "matrix: ask_user -> question + options, reply completes turn",
    "matrix: error frame -> session stays usable, retry succeeds",
    "matrix: session end/resume -> ended then resume 404",
    "matrix: goal create + poll -> terminal status",
]


def _read_required(path: Path) -> str:
    assert path.is_file(), f"missing required file: {path}"
    return path.read_text(encoding="utf-8")


def _checklist_text() -> str:
    return _read_required(CHECKLIST)


def _run_script(args: list[str], *, env: dict[str, str] | None = None, timeout: int = 90):
    assert SCRIPT.is_file(), f"missing required script: {SCRIPT}"
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=ROOT,
        env=full_env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _stub_flutter(tmp_path: Path, *, test_exit: int = 0) -> tuple[Path, Path, Path]:
    """Build an isolated root with the script, a `mobile/` dir and a stub flutter."""
    isolated_root = tmp_path / "repo"
    isolated_script = isolated_root / "tests" / "app" / "demo" / SCRIPT.name
    isolated_script.parent.mkdir(parents=True, exist_ok=True)
    isolated_script.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    isolated_script.chmod(0o755)
    mobile = isolated_root / "mobile"
    mobile.mkdir(parents=True, exist_ok=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "flutter-calls.log"
    flutter = bin_dir / "flutter"
    flutter.write_text(
        f"""#!{sys.executable}
import os, pathlib, sys

log = pathlib.Path(os.environ["FLUTTER_STUB_LOG"])
with open(log, "a", encoding="utf-8") as handle:
    handle.write(os.getcwd() + "\\t" + " ".join(sys.argv[1:]) + "\\n")

args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("Flutter 3.44.2 • channel stable")
    print("Tools • Dart 3.12.2 • DevTools 2.57.0")
    sys.exit(0)
if args[:1] == ["devices"]:
    print("Found 2 connected devices:")
    print("  Linux (desktop) • linux • linux-x64")
    print("  Chrome (web) • chrome • web-javascript")
    sys.exit(0)
if args[:1] == ["pub"]:
    print("Got dependencies!")
    sys.exit(0)
if args[:1] == ["analyze"]:
    print("No issues found!")
    sys.exit(0)
if args[:1] == ["test"]:
    if {test_exit}:
        print("stub flutter test failed")
        sys.exit({test_exit})
    print("All tests passed!")
    sys.exit(0)
if args[:2] == ["build", "apk"] and "--release" in args:
    out = pathlib.Path("build/app/outputs/flutter-apk/app-release.apk")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"stub-apk-content\\n")
    print(f"Built {{out}}")
    sys.exit(0)
print("stub flutter: unhandled", args)
sys.exit(0)
""",
        encoding="utf-8",
    )
    flutter.chmod(0o755)
    tailscale = bin_dir / "tailscale"
    tailscale.write_text(
        "#!/usr/bin/env bash\n"
        "if [ \"${1:-}\" = \"ip\" ] && [ \"${2:-}\" = \"-4\" ]; then\n"
        "  echo 100.84.179.16\n"
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    tailscale.chmod(0o755)
    return isolated_root, isolated_script, log


# ─── checklist ──────────────────────────────────────────────────────────────


def test_checklist_covers_every_scope_item():
    text = _checklist_text()
    lower = text.lower()

    required_terms = [
        # Pairing over Tailscale
        "http://<tailnet>:8000",
        "100.84.179.16",
        "magicdns",
        "test connection",
        "keystore",
        "unpair",
        # Streaming turn
        "streaming",
        "tool card",
        "approve",
        "approve for this session",
        "deny",
        "ask_user",
        "markdown",
        "code block",
        "retry",
        "max_iterations",
        # Sessions and goals
        "sessions",
        "goals",
        "completed",
        "failed",
        "terminal",
        # Profile frame timings
        "flutter run --profile",
        "devtools",
        "10-turn",
        "16 ms",
        # Appearance
        "text scale 2.0",
        "small screen",
        "dark",
        "light",
        "reduced motion",
        "haptics",
        "lightimpact",
        # Structure
        "action",
        "expected result",
        "evidence to record",
    ]
    missing = [term for term in required_terms if term not in lower]
    assert not missing, f"checklist missing scope terms: {missing}"

    assert lower.count("expected result") >= 6, "each scope item needs an Expected result"
    assert lower.count("evidence to record") >= 6, "each scope item needs Evidence to record"
    assert "action" in lower, "each scope item needs an Action"


def test_checklist_results_table_closing_step_and_automated_block():
    text = _checklist_text()
    lower = text.lower()

    for field in (
        "device model",
        "android version",
        "apk git sha",
        "sha256",
        "date",
        "pass/fail",
    ):
        assert field in lower, f"details/results header missing {field!r}"

    closing_terms = [
        "focused issue",
        "device + repro",
        "docs/specs/mobile-app.md",
        "not done",
    ]
    missing = [term for term in closing_terms if term not in lower]
    assert not missing, f"closing step missing: {missing}"

    assert "automated run results" in lower, "missing automated run results section"
    for marker in (
        "tests/app/demo/mobile-device-verification.sh preflight",
        "tests/app/demo/mobile-device-verification.sh live --fixture",
        "| check | result | evidence |",
        "**verdict:** pass",
        "matrix: consent answer \"approve\"",
        "apk sha256",
        "not run here",
        "token:create phone",
    ):
        assert marker in lower, f"automated run section missing {marker!r}"


def test_model_document_passes_gate():
    assert MODEL.is_file(), f"missing required model document: {MODEL}"
    result = subprocess.run(
        [
            "python3",
            "guards/check_model.py",
            "docs/models/mobile-device-verification.md",
            "--root",
            ".",
            "--gate",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, (
        f"model gate failed ({result.returncode}):\n{result.stdout}\n{result.stderr}"
    )


# ─── preflight ──────────────────────────────────────────────────────────────


def test_preflight_with_stub_flutter_runs_ci_commands_and_hashes_apk(tmp_path):
    assert SCRIPT.is_file(), f"missing required script: {SCRIPT}"
    isolated_root, isolated_script, log = _stub_flutter(tmp_path)
    env = {
        "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        "FLUTTER_STUB_LOG": str(log),
    }
    result = subprocess.run(
        ["bash", str(isolated_script)],
        cwd=isolated_root,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, f"preflight failed:\n{output}"

    calls = []
    for line in log.read_text(encoding="utf-8").splitlines():
        cwd, args = line.split("\t", 1)
        calls.append((Path(cwd), args))
    mobile = (isolated_root / "mobile").resolve()

    commands = [args for _, args in calls]
    for expected in ("--version", "analyze", "test", "build apk --release"):
        assert any(
            cmd == expected or cmd.startswith(expected + " ") for cmd in commands
        ), f"flutter stub never saw {expected!r}; saw {commands}"
    assert all(cwd.resolve() == mobile for cwd, _ in calls), (
        f"flutter commands must run in mobile/ ({mobile}); saw {calls}"
    )

    expected_sha = hashlib.sha256(b"stub-apk-content\n").hexdigest()
    assert "app-release.apk" in output, "preflight did not print the APK path"
    assert expected_sha in output, "preflight did not print the APK sha256"
    assert "100.84.179.16" in output and "http://100.84.179.16:8000" in output, (
        "preflight did not print the tailnet URL"
    )
    assert "no android device" in output.lower(), (
        "preflight must state plainly that no Android device is attached"
    )
    assert "Flutter 3.44.2" in output and "Dart 3.12.2" in output, (
        "preflight did not print Flutter/Dart versions"
    )
    assert "| Check | Result | Evidence |" in output, "missing markdown result block"


def test_preflight_fails_when_flutter_test_fails(tmp_path):
    assert SCRIPT.is_file(), f"missing required script: {SCRIPT}"
    isolated_root, isolated_script, log = _stub_flutter(tmp_path, test_exit=7)
    result = subprocess.run(
        ["bash", str(isolated_script), "preflight"],
        cwd=isolated_root,
        env={
            **os.environ,
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "FLUTTER_STUB_LOG": str(log),
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0, "preflight must fail when flutter test exits non-zero"
    assert "FAIL" in (result.stdout + result.stderr), "failing preflight must print FAIL"


# ─── live / live --fixture ──────────────────────────────────────────────────


def _fixture_output() -> str:
    assert SCRIPT.is_file(), f"missing required script: {SCRIPT}"
    sentinel = "ctx_owner_sentinel_fixture_must_not_use_or_print"
    result = _run_script(
        ["live", "--fixture"],
        env={"CORTEX_TOKEN": sentinel},
        timeout=60,
    )
    assert result.returncode == 0, (
        f"live --fixture failed ({result.returncode}):\n{result.stdout}\n{result.stderr}"
    )
    output = result.stdout + result.stderr
    assert sentinel not in output, "fixture mode printed the caller's CORTEX_TOKEN"
    return output


def test_live_fixture_end_to_end_matrix_and_markdown_block():
    output = _fixture_output()

    assert "| Check | Result | Evidence |" in output, "missing markdown table header"
    for check in COMMON_CHECKS:
        assert f"| {check} | PASS |" in output, f"missing passing check row: {check}"
    for check in MATRIX_CHECKS:
        assert f"| {check} | PASS |" in output, f"missing passing matrix row: {check}"
    assert "| FAIL |" not in output, f"unexpected failing row:\n{output}"
    assert "**Verdict:** PASS" in output, "missing PASS verdict"

    # Witnesses: the exact frames/fields/outcomes are observable, not just exit 0.
    assert "frames=turn,thinking,text,text,done" in output
    assert "done_fields=final_message,tool_calls,iterations" in output
    assert "tool=fixture_tool; call_id=call-fixture-tool-1; paired=True" in output
    assert (
        "options=approve + approve for this session + deny; equals CONSENT_OPTIONS=True"
        in output
    ), "consent options must equal CONSENT_OPTIONS verbatim"
    assert "decision=approve; tool_start=1; tool_done=1" in output
    assert "decision=approve_session; tool_start=1; tool_done=1" in output
    assert "decision=deny; tool_start=0; tool_done=0" in output
    assert "question=Which option do you want?; options=Option A + Option B" in output
    assert "error_code=max_iterations; retry_done=True; same_session=True" in output
    assert "resume_200=True; end_state=ended; resume_after_end=404" in output
    assert "terminal=completed; polls=2; description_prefix=mobile-verify-" in output

    # The fixture's own token is generated in-process and must never be printed.
    assert "ctx_" not in output, "fixture output leaked a token"
    assert "Bearer" not in output and "Authorization" not in output


def test_live_unreachable_base_url_exits_nonzero_and_never_prints_token():
    assert SCRIPT.is_file(), f"missing required script: {SCRIPT}"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    sentinel = "ctx_sentinel_secret_do_not_print_9f3a"
    result = _run_script(
        [
            "live",
            "--base-url",
            f"http://127.0.0.1:{port}",
            "--token",
            sentinel,
        ],
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0, "live against an unreachable port must exit non-zero"
    assert sentinel not in output, "script printed the token on a failing live run"
    assert "Bearer" not in output and "Authorization" not in output
    assert "| Check | Result | Evidence |" in output, "missing markdown result block"
    assert "| FAIL |" in output, "unreachable live run must report FAIL rows"


def test_live_env_base_url_and_token_are_used_without_printing_token():
    assert SCRIPT.is_file(), f"missing required script: {SCRIPT}"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    sentinel = "ctx_env_sentinel_secret_do_not_print_a7c2"
    result = _run_script(
        ["live"],
        env={"CORTEX_BASE_URL": base_url, "CORTEX_TOKEN": sentinel},
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0, "live against a closed env port must exit non-zero"
    assert base_url in output, (
        "live output must name the CORTEX_BASE_URL it resolved"
    )
    assert sentinel not in output, "script printed the CORTEX_TOKEN sentinel"
    assert "Bearer" not in output and "Authorization" not in output
    assert "| Check | Result | Evidence |" in output, "missing markdown result block"
    assert "| FAIL |" in output, "unreachable live run must report FAIL rows"


def test_help_and_unknown_args():
    assert SCRIPT.is_file(), f"missing required script: {SCRIPT}"
    help_result = _run_script(["--help"], timeout=15)
    assert help_result.returncode == 0
    assert "preflight" in help_result.stdout and "live" in help_result.stdout
    assert "CORTEX_GOAL_TIMEOUT_S" in help_result.stdout
    bad_mode = _run_script(["not-a-mode"], timeout=15)
    assert bad_mode.returncode != 0
    bad_args = _run_script(["live", "--not-a-flag"], timeout=15)
    assert bad_args.returncode != 0
