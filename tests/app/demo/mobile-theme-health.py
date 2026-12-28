#!/usr/bin/env python3
"""The demo of the persisted theme and health history (#255), surface ``lib``.

Walks the acceptance criteria AC-1..AC-12 of tickets #266 and #267 in order
against the checkout:

* The Dart demo tests in ``mobile/test/theme_health_demo_test.dart`` run
  through ``flutter test`` at the public app seams: the real theme store,
  controllers, ``CortexApp``, ``StatusScreen`` and health history, with the
  existing fake API and notification doubles. No real ``MethodChannel`` is
  constructed.
* Each step AC-1..AC-12 requires its named ``AC-n — ...`` test to appear in the
  output and ``flutter test`` to exit 0. On a tree where the feature or its
  demo test is missing the suite fails to load or compile, so every step is
  reported FAILED.

AC-6 additionally runs ``flutter analyze`` and ``flutter test
test/theme_persistence_test.dart test/design_system_test.dart`` in
``<root>/mobile`` and fails unless both exit 0.

Limits: this is the hermetic ``lib`` demo. It runs no Android device and no
live Cortex server. The full ``flutter test`` suite and
``flutter build apk --release`` are verified separately by the mobile CI job.
It needs no Python virtualenv; with ``--root <copy>`` it runs the Flutter
commands in ``<copy>/mobile``.

    python3 tests/app/demo/mobile-theme-health.py [--root DIR] [--out PATH]
                                                   [--transcript-label TEXT]

A demo, not a test: it exits 0 only when every criterion holds; the transcript
at ``--out`` is its by-product. Plain Python 3, stdlib only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

#: The repo root: tests/app/demo/mobile-theme-health.py -> the checkout.
DEFAULT_ROOT = Path(__file__).resolve().parents[3]

#: Outside git, next to the other demo transcripts.
DEFAULT_OUT = Path.home() / ".local/state/agentic-workflow/demos/mobile-theme-health/run.txt"

FLUTTER_COMMAND = ["flutter", "test", "test/theme_health_demo_test.dart", "--reporter", "expanded"]

#: The AC-6 checks: static analysis and the named theme/design-system tests.
AC6_COMMANDS = (
    ["flutter", "analyze"],
    ["flutter", "test", "test/theme_persistence_test.dart", "test/design_system_test.dart"],
)

#: What each step shows, printed as ``AC-<n> — <what the step shows> — ok|FAILED``.
STEP_TEXT = {
    1: "the stored light theme is read before the first frame and opens light",
    2: "dark persists across a cold start and a fresh install opens dark",
    3: "unknown storage or a failed write falls back to dark without error",
    4: "unpairing removes the pairing keys only and keeps the theme choice",
    5: "status-bar and navigation-bar icon brightness follows the active theme",
    6: "theme tests and the design-system no-magic-numbers scanner exist and stay green",
    7: "a successful /health answer records samples and a failure keeps history",
    8: "each component keeps at most the last 12 samples, dropping the oldest",
    9: "no caption is drawn under a component row before two samples",
    10: "the caption shows the exact stable, last-change and faster/slower/unchanged forms",
    11: "unpairing or pairing a different server clears the component history",
    12: "the caption uses tokens and long captions wrap at 320 dp with 2.0x text",
}


class Transcript:
    """The run log, flushed after every line so a crash keeps what happened."""

    def __init__(self, path: Path, header: list[str]) -> None:
        self.path = path
        self.lines: list[str] = list(header)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.flush()

    def add(self, line: str = "") -> None:
        self.lines.append(line)
        self.flush()

    def add_output(self, text: str) -> None:
        for line in text.splitlines():
            self.lines.append(line)
        self.flush()

    def flush(self) -> None:
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def ac_line(criterion: int, outcome: str, detail: str = "") -> str:
    line = f"AC-{criterion} — {STEP_TEXT[criterion]} — {outcome}"
    if detail:
        line += f": {detail}"
    return line


def emit(transcript: Transcript, line: str) -> None:
    print(line, flush=True)
    transcript.add(line)


def run_flutter(
    root: Path, command: list[str], transcript: Transcript
) -> tuple[str, int | None]:
    """Run *command* in ``<root>/mobile``; return output and exit code (None if flutter is missing)."""
    mobile = root / "mobile"
    if not mobile.is_dir():
        raise RuntimeError(f"{mobile} does not exist; pass --root with the repo checkout")
    transcript.add("")
    transcript.add("$ " + " ".join(command))
    transcript.add(f"cwd: {mobile}")
    try:
        completed = subprocess.run(
            command,
            cwd=str(mobile),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        message = "error: `flutter` is not on PATH; install Flutter to run the demo"
        print(message, flush=True)
        transcript.add(message)
        return "", None

    output = completed.stdout or ""
    transcript.add("--- output ---")
    transcript.add_output(output)
    transcript.add("--- end output ---")
    transcript.add(f"exit: {completed.returncode}")
    return output, completed.returncode


def run_flutter_test(root: Path, transcript: Transcript) -> tuple[str, int | None]:
    """Run the demo test; return its output and exit code (None if flutter is missing)."""
    return run_flutter(root, FLUTTER_COMMAND, transcript)


def names_criterion(output: str, criterion: int) -> bool:
    needle = f"AC-{criterion} —"
    return any(needle in line for line in output.splitlines())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Demo of the persisted theme and health history (#255) on the lib surface.",
    )
    parser.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help="the checkout to drive (default: the repo root)",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="where the transcript is written",
    )
    parser.add_argument(
        "--transcript-label",
        default="",
        help="an optional label recorded in the transcript header",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    header = ["demo mobile-theme-health — persisted theme and health history (#255)"]
    if args.transcript_label:
        header.append(f"label: {args.transcript_label}")
    header.append(f"root: {root}")
    header.append(f"utc: {started}")
    transcript = Transcript(out, header)

    failed: list[str] = []
    try:
        # AC-1..AC-12 are all driven by the Dart demo tests through flutter test.
        output, returncode = run_flutter_test(root, transcript)
        # AC-6 additionally runs the named checks in mobile/.
        ac6_checks = [
            (command, *run_flutter(root, command, transcript))
            for command in AC6_COMMANDS
        ]
        for criterion in range(1, 13):
            named = names_criterion(output, criterion)
            ac6_ok = True
            ac6_detail = ""
            if criterion == 6:
                ac6_ok = all(code == 0 for _, _, code in ac6_checks)
                if not ac6_ok:
                    ac6_detail = "; ".join(
                        f"`{' '.join(command)}` exited "
                        f"{code if code is not None else 'missing flutter'}"
                        for command, _, code in ac6_checks
                        if code != 0
                    )
            if returncode == 0 and named and ac6_ok:
                emit(transcript, ac_line(criterion, "ok"))
                continue
            failed.append(f"AC-{criterion}")
            if returncode is None:
                detail = "`flutter` is not on PATH"
            elif returncode != 0 and not named:
                detail = (
                    f"flutter test exited {returncode} and the output does not name "
                    f"AC-{criterion}"
                )
            elif returncode != 0:
                detail = f"flutter test exited {returncode}"
            else:
                detail = f"the output does not name AC-{criterion}"
            if ac6_detail:
                detail = f"{detail}; {ac6_detail}"
            emit(transcript, ac_line(criterion, "FAILED", detail))

        if failed:
            emit(transcript, f"failed: {', '.join(failed)}")
            transcript.add("exit: 1")
            return 1
        transcript.add("exit: 0")
        return 0
    except Exception as exc:  # noqa: BLE001 - a demo never exits 0 on an exception
        message = f"error: {type(exc).__name__}: {exc}"
        print(message, flush=True)
        transcript.add(message)
        transcript.add("exit: 1")
        return 1


if __name__ == "__main__":
    sys.exit(main())
