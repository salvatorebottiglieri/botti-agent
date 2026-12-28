#!/usr/bin/env python3
"""The demo of the share intent (#252), surface ``lib``.

Walks the acceptance criteria in order against the checkout:

* AC-1 reads the real ``AndroidManifest.xml`` and checks the share filter on
  ``.MainActivity`` and the sole permission.
* AC-2..AC-9 run ``mobile/test/share_demo_test.dart`` through ``flutter test``
  at the ``lib`` seam (the real app, the real ``cortex/share`` channel) and
  check each criterion is named and the suite exits 0.

    python3 tests/app/demo/mobile-share-intent.py [--root DIR] [--out PATH]
                                                  [--transcript-label TEXT]

A demo, not a test: it exits 0 only when every criterion holds; the transcript
at ``--out`` is its by-product. Plain Python 3, stdlib only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ANDROID = "{http://schemas.android.com/apk/res/android}"

#: The repo root: tests/app/demo/mobile-share-intent.py -> the checkout.
DEFAULT_ROOT = Path(__file__).resolve().parents[3]

#: Outside git, next to the other demo transcripts.
DEFAULT_OUT = (
    Path.home() / ".local/state/agentic-workflow/demos/mobile-share-intent/run.txt"
)

FLUTTER_COMMAND = ["flutter", "test", "test/share_demo_test.dart", "--reporter", "expanded"]

#: What each step shows, printed as ``AC-<n> — <what the step shows> — ok|FAILED``.
STEP_TEXT = {
    1: "the manifest offers Cortex to the text/plain share sheet",
    2: "the app reads the pending share over cortex/share takeSharedContent",
    3: "a text/plain share fills the composer verbatim and selects Chat",
    4: "the share sends nothing",
    5: "a non-text or blank share leaves the composer untouched",
    6: "a share during a streaming turn fills the field and disables Send",
    7: "a share into an ended or idle session prefills an empty conversation",
    8: "a second share replaces the composer draft",
    9: "unpaired the share waits with the pairing notice and prefills after pairing",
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


# ─── AC-1: the manifest ─────────────────────────────────────────────────────


def manifest_problems(root: Path) -> list[str]:
    """Every way the real manifest fails AC-1; empty when it holds."""
    path = root / "mobile" / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    if not path.is_file():
        return [f"missing {path}"]
    manifest = ET.parse(path).getroot()
    problems: list[str] = []

    permissions = [node.get(f"{ANDROID}name") for node in manifest.findall("uses-permission")]
    # The share entry adds no permission of its own: the permissions belong to
    # the network, notifications (#260) and voice input (#253).
    if permissions != [
        "android.permission.INTERNET",
        "android.permission.RECORD_AUDIO",
        "android.permission.POST_NOTIFICATIONS",
    ]:
        problems.append(
            "uses-permission is not INTERNET + RECORD_AUDIO + POST_NOTIFICATIONS: "
            + (", ".join(str(name) for name in permissions) or "none")
        )

    application = manifest.find("application")
    if application is None:
        return problems + ["the manifest has no <application>"]
    activities = application.findall("activity")
    activity = next(
        (node for node in activities if node.get(f"{ANDROID}name") == ".MainActivity"),
        None,
    )
    if activity is None:
        return problems + ["no .MainActivity <activity> in the manifest"]

    if activity.get(f"{ANDROID}exported") != "true":
        problems.append(
            f".MainActivity exported is {activity.get(f'{ANDROID}exported')!r}, not 'true'"
        )
    if activity.get(f"{ANDROID}launchMode") != "singleTop":
        problems.append(
            f".MainActivity launchMode is {activity.get(f'{ANDROID}launchMode')!r}, "
            "not 'singleTop'"
        )

    share_filter = None
    for intent_filter in activity.findall("intent-filter"):
        actions = {node.get(f"{ANDROID}name") for node in intent_filter.findall("action")}
        categories = {node.get(f"{ANDROID}name") for node in intent_filter.findall("category")}
        mime_types = {node.get(f"{ANDROID}mimeType") for node in intent_filter.findall("data")}
        if (
            "android.intent.action.SEND" in actions
            and "android.intent.category.DEFAULT" in categories
            and "text/plain" in mime_types
        ):
            share_filter = intent_filter
            break
    if share_filter is None:
        problems.append(
            "no <intent-filter> on .MainActivity with ACTION_SEND, CATEGORY_DEFAULT "
            "and <data android:mimeType=\"text/plain\">"
        )
    return problems


# ─── AC-2..AC-9: the mobile demo test ───────────────────────────────────────


def run_flutter_test(root: Path, transcript: Transcript) -> tuple[str, int | None]:
    """Run the demo test; return its output and exit code (None if flutter is missing)."""
    mobile = root / "mobile"
    if not mobile.is_dir():
        raise RuntimeError(f"{mobile} does not exist; pass --root with the repo checkout")
    transcript.add("")
    transcript.add("$ " + " ".join(FLUTTER_COMMAND))
    transcript.add(f"cwd: {mobile}")
    try:
        completed = subprocess.run(
            FLUTTER_COMMAND,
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


def names_criterion(output: str, criterion: int) -> bool:
    needle = f"AC-{criterion} —"
    return any(needle in line for line in output.splitlines())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Demo of the mobile share intent (#252) on the lib surface.",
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

    header = ["demo mobile-share-intent — share text and links into the Cortex composer (#252)"]
    if args.transcript_label:
        header.append(f"label: {args.transcript_label}")
    header.append(f"root: {root}")
    header.append(f"utc: {started}")
    transcript = Transcript(out, header)

    failed: list[str] = []
    try:
        # AC-1: the manifest, read from disk.
        manifest = root / "mobile" / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
        transcript.add("")
        transcript.add(f"$ read {manifest}")
        problems = manifest_problems(root)
        if problems:
            failed.append("AC-1")
            emit(transcript, ac_line(1, "FAILED", "; ".join(problems)))
        else:
            emit(transcript, ac_line(1, "ok"))

        # AC-2..AC-9: the mobile demo test through flutter test.
        output, returncode = run_flutter_test(root, transcript)
        for criterion in range(2, 10):
            named = names_criterion(output, criterion)
            if returncode == 0 and named:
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
