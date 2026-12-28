#!/usr/bin/env python3
"""The demo of the read-only minions surface (#256, ticket #270), surface ``lib``.

Walks the acceptance criteria AC-1..AC-7 in order against the checkout:

* AC-1, AC-2, AC-3, AC-4 and AC-7 run ``mobile/test/minions_demo_test.dart``
  through ``flutter test`` at the ``lib`` seam (the real app, the real
  ``HttpCortexApi`` over a recording ``MockClient`` and the shared fakes) and
  check each criterion is named in the output and the suite exits 0.
* AC-5 runs ``flutter analyze`` and the named client/widget/design-system
  suites from ``mobile/`` and emits ok only when both exit 0.
* AC-6 reads ``docs/specs/mobile-app.md`` and checks the ``Not done`` section no
  longer lists the minions admin surface while iOS and voice stay listed.

Limits: this is the hermetic ``lib`` demo. It runs no Android device and no
live Cortex server; the client is driven over a recording ``MockClient`` and
the screens over the shared fakes. ``flutter build apk --release`` is verified
separately by the mobile CI job.

    python3 tests/app/demo/mobile-minions.py [--root DIR] [--out PATH]
                                             [--transcript-label TEXT]

A demo, not a test: it exits 0 only when every criterion holds; the transcript
at ``--out`` is its by-product. Plain Python 3, stdlib only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

#: The repo root: tests/app/demo/mobile-minions.py -> the checkout.
DEFAULT_ROOT = Path(__file__).resolve().parents[3]

#: Outside git, next to the other demo transcripts.
DEFAULT_OUT = Path.home() / ".local/state/agentic-workflow/demos/mobile-minions/run.txt"

FLUTTER_COMMAND = ["flutter", "test", "test/minions_demo_test.dart", "--reporter", "expanded"]
FLUTTER_ANALYZE_COMMAND = ["flutter", "analyze"]
FLUTTER_SUITES_COMMAND = [
    "flutter",
    "test",
    "test/api_client_test.dart",
    "test/minions_test.dart",
    "test/design_system_test.dart",
]

#: The criteria the one lib demo test names in its output.
DEMO_TEST_ACS = (1, 2, 3, 4, 7)

#: What each step shows, printed as ``AC-<n> — <what the step shows> — ok|FAILED``.
STEP_TEXT = {
    1: "the Status card is passive, then the list loads rows in server order",
    2: "the detail renders fields, nulls, metadata, 404 and errors",
    3: "the list shows loading, empty, error and refresh, and 320 dp text scale 2 fits",
    4: "every minions request is a GET under /admin/minions and no write control exists",
    5: "flutter analyze and the API-client, minions and design-system suites are green",
    6: "the mobile-app Not done section no longer lists the minions admin surface",
    7: "the paired app flows Status to Minions to detail to refresh through two GET routes",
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


def add_tail(transcript: Transcript, text: str, limit: int = 120) -> None:
    lines = text.splitlines()
    if not lines:
        transcript.add("(no output)")
        return
    if len(lines) > limit:
        transcript.add(f"... ({len(lines) - limit} lines omitted)")
        lines = lines[-limit:]
    transcript.add_output("\n".join(lines))


def run_command(
    root: Path,
    transcript: Transcript,
    command: list[str],
) -> tuple[str, int | None]:
    """Run one flutter command in ``<root>/mobile``; return output and exit code."""
    mobile = root / "mobile"
    if not mobile.is_dir():
        message = f"error: {mobile} does not exist; pass --root with the repo checkout"
        print(message, flush=True)
        transcript.add(message)
        return "", None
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
    transcript.add("--- output tail ---")
    add_tail(transcript, output)
    transcript.add("--- end output tail ---")
    transcript.add(f"exit: {completed.returncode}")
    return output, completed.returncode


def names_criterion(output: str, criterion: int) -> bool:
    needle = f"AC-{criterion} —"
    return any(needle in line for line in output.splitlines())


def criterion_result(
    output: str,
    returncode: int | None,
    criterion: int,
) -> tuple[bool, str]:
    """(ok, failure detail) for one AC carried by the demo test output."""
    named = names_criterion(output, criterion)
    if returncode == 0 and named:
        return True, ""
    if returncode is None:
        detail = "`flutter` is not on PATH"
    elif returncode != 0 and not named:
        detail = (
            f"flutter test exited {returncode} and the output does not name AC-{criterion}"
        )
    elif returncode != 0:
        detail = f"flutter test exited {returncode}"
    else:
        detail = f"the output does not name AC-{criterion}"
    return False, detail


# ─── AC-6: docs/specs/mobile-app.md Not done ────────────────────────────────


def not_done_section(text: str) -> str | None:
    marker = "## Not done"
    if marker not in text:
        return None
    rest = text.split(marker, 1)[1]
    end = rest.find("\n## ")
    return rest if end == -1 else rest[:end]


def not_done_problems(root: Path) -> tuple[list[str], str]:
    """(problems, section text) of the real mobile-app.md Not done section."""
    path = root / "docs" / "specs" / "mobile-app.md"
    if not path.is_file():
        return [f"missing {path}"], ""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        return [f"cannot read {path}: {error}"], ""
    section = not_done_section(text)
    if section is None:
        return ["docs/specs/mobile-app.md has no ## Not done section"], ""
    problems: list[str] = []
    lowered = section.lower()
    if "minions admin surface" in lowered:
        problems.append('the Not done section still lists the minions admin surface')
    if "minions" in lowered:
        problems.append("the Not done section still mentions minions")
    if "ios" not in lowered:
        problems.append("iOS is no longer listed in Not done")
    if "voice" not in lowered:
        problems.append("voice is no longer listed in Not done")
    return problems, section


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Demo of the read-only minions surface (#256, ticket #270) on the lib surface.",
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

    header = ["demo mobile-minions — read-only minions surface (#256, ticket #270)"]
    if args.transcript_label:
        header.append(f"label: {args.transcript_label}")
    header.append(f"root: {root}")
    header.append(f"utc: {started}")
    transcript = Transcript(out, header)

    failed: list[str] = []
    try:
        # AC-1, AC-2, AC-3, AC-4 and AC-7 share the one lib demo test run.
        demo_output, demo_code = run_command(root, transcript, FLUTTER_COMMAND)
        for criterion in (1, 2, 3, 4):
            ok, detail = criterion_result(demo_output, demo_code, criterion)
            if ok:
                emit(transcript, ac_line(criterion, "ok"))
                transcript.add(
                    f"detail: flutter test exited 0 and named AC-{criterion} in its output"
                )
            else:
                failed.append(f"AC-{criterion}")
                emit(transcript, ac_line(criterion, "FAILED", detail))

        # AC-5: flutter analyze and the named client/widget/design-system suites.
        _analyze_output, analyze_code = run_command(root, transcript, FLUTTER_ANALYZE_COMMAND)
        _suites_output, suites_code = run_command(root, transcript, FLUTTER_SUITES_COMMAND)
        if analyze_code == 0 and suites_code == 0:
            emit(transcript, ac_line(5, "ok"))
            transcript.add("detail: flutter analyze and the named suites exited 0")
        else:
            failed.append("AC-5")
            reasons: list[str] = []
            if analyze_code is None:
                reasons.append("`flutter` is not on PATH or mobile/ is missing")
            elif analyze_code != 0:
                reasons.append(f"flutter analyze exited {analyze_code}")
            if suites_code is None:
                reasons.append("`flutter` is not on PATH or mobile/ is missing")
            elif suites_code != 0:
                reasons.append(f"the named suites exited {suites_code}")
            emit(transcript, ac_line(5, "FAILED", "; ".join(reasons)))

        # AC-6: docs/specs/mobile-app.md Not done.
        docs_path = root / "docs" / "specs" / "mobile-app.md"
        transcript.add("")
        transcript.add(f"$ read {docs_path}")
        problems, section = not_done_problems(root)
        if section:
            transcript.add("--- Not done section ---")
            add_tail(transcript, section.strip(), limit=40)
            transcript.add("--- end Not done section ---")
        if problems:
            failed.append("AC-6")
            emit(transcript, ac_line(6, "FAILED", "; ".join(problems)))
        else:
            emit(transcript, ac_line(6, "ok"))
            transcript.add("detail: the Not done section keeps iOS and voice, without the minions surface")

        # AC-7: the paired-app flow from the same demo test run.
        ok, detail = criterion_result(demo_output, demo_code, 7)
        if ok:
            emit(transcript, ac_line(7, "ok"))
            transcript.add("detail: flutter test exited 0 and named AC-7 in its output")
        else:
            failed.append("AC-7")
            emit(transcript, ac_line(7, "FAILED", detail))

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
