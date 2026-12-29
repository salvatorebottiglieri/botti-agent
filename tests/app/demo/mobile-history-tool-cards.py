#!/usr/bin/env python3
"""The demo of reconstructed history tool cards (#279), surface ``lib``.

Walks the acceptance criteria AC-1..AC-8 in order against the checkout:

* AC-1 calls the real ``GET /sessions/{id}`` route function and ``MessageResponse``
  schema in ``<root>/src`` with a fake repository returning user, assistant
  ``tool_calls`` and ``tool_result`` rows, and asserts the serialized JSON has
  ``tool_call_id`` and preserves every ``tool_calls`` entry's ``id``, ``name``
  and ``arguments``.
* AC-2..AC-8 run ``mobile/test/history_tool_cards_demo_test.dart`` through
  ``flutter test`` at the public Dart seams (model parsing, history
  reconstruction, ``ChatController``/``ChatScreen``/``ToolCard``, the history
  cache codec and the docs/contract files) and require each named
  ``AC-n — ...`` test to appear in the output and ``flutter test`` to exit 0.

The Python interpreter for AC-1 is resolved as: ``--python``, then the
``CORTEX_PYTHON`` environment variable, then ``sys.executable`` if it can
import FastAPI/Pydantic, then the sibling ``../cortex/.venv/bin/python``.
``PYTHONPATH`` is set to ``<root>/src``.

    python3 tests/app/demo/mobile-history-tool-cards.py [--root DIR] [--out PATH]
                                                        [--python PATH]
                                                        [--transcript-label TEXT]

A demo, not a test: it exits 0 only when every criterion holds; the transcript
at ``--out`` is its by-product. Plain Python 3, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

#: The repo root: tests/app/demo/mobile-history-tool-cards.py -> the checkout.
DEFAULT_ROOT = Path(__file__).resolve().parents[3]

#: Outside git, next to the other demo transcripts.
DEFAULT_OUT = (
    Path.home() / ".local/state/agentic-workflow/demos/mobile-history-tool-cards/run.txt"
)

FLUTTER_COMMAND = [
    "flutter",
    "test",
    "test/history_tool_cards_demo_test.dart",
    "--reporter",
    "expanded",
]

#: What each step shows, printed as ``AC-<n> — <what the step shows> — ok|FAILED``.
STEP_TEXT = {
    1: "GET /sessions/{id} exposes the stored tool_call_id and keeps tool_calls fields",
    2: "ChatMessage and ToolCall parse tool_calls and tool_call_id leniently",
    3: "reopened history groups stored rows per user turn with no plain tool_result text",
    4: "stored tool calls render as success and failure ToolCard cards",
    5: "legacy id-less results, orphan results and unmatched calls reconstruct safely",
    6: "final answer and reasoning stay out of tool output and read-aloud",
    7: "arguments round-trip through the history cache and reconcile keeps one card per call",
    8: "docs state the reconstruction and the route, contract and widget suites exist",
}

#: The AC-1 probe: calls the real route and schema inside the checkout's src.
AC1_PROBE = r"""
import asyncio, json
from uuid import uuid4
from cortex.api.routes.sessions import get_session
from cortex.sessions.models import Message, MessageRole, Session, SessionState

async def main():
    session = Session(id=uuid4(), state=SessionState.ACTIVE)
    call = {"id": "call_1", "name": "file_read", "arguments": {"path": "README.md"}}
    messages = [
        Message(session_id=session.id, role=MessageRole.USER, content="read the readme"),
        Message(session_id=session.id, role=MessageRole.ASSISTANT, content="", tool_calls=[call]),
        Message(session_id=session.id, role=MessageRole.TOOL_RESULT, content="hello", tool_call_id="call_1"),
        Message(session_id=session.id, role=MessageRole.ASSISTANT, content="Here it is"),
    ]
    class Repo:
        async def get(self, session_id):
            return session
        async def get_messages(self, session_id, limit=50):
            return messages
    result = await get_session(session.id, key="demo-key", session_repo=Repo(), limit=50)
    payload = result.model_dump(mode="json")
    print(json.dumps({"messages": payload["messages"]}))

asyncio.run(main())
"""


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


def _can_import_fastapi(python: str) -> bool:
    try:
        completed = subprocess.run(
            [python, "-c", "import fastapi, pydantic"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return False
    return completed.returncode == 0


def resolve_python(explicit: str | None, root: Path) -> str:
    """--python, CORTEX_PYTHON, sys.executable when it has the deps, else sibling venv."""
    if explicit:
        return explicit
    env_python = os.environ.get("CORTEX_PYTHON")
    if env_python:
        return env_python
    if sys.executable and _can_import_fastapi(sys.executable):
        return sys.executable
    for base in (root.parent, DEFAULT_ROOT.parent):
        sibling = base / "cortex" / ".venv" / "bin" / "python"
        if sibling.is_file() and _can_import_fastapi(str(sibling)):
            return str(sibling)
    return sys.executable


def run_ac1(root: Path, python: str, transcript: Transcript) -> tuple[bool, str]:
    """Call the real route and schema in <root>/src; return (ok, failure detail)."""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{root / 'src'}{os.pathsep}{existing}" if existing else str(root / "src")
    transcript.add("")
    transcript.add(f"$ {python} -c <AC-1 route probe>")
    transcript.add(f"PYTHONPATH: {env['PYTHONPATH']}")
    try:
        completed = subprocess.run(
            [python, "-c", AC1_PROBE],
            cwd=str(root),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        detail = f"cannot run {python}: {exc}"
        transcript.add(detail)
        return False, detail

    output = completed.stdout or ""
    transcript.add("--- output ---")
    transcript.add_output(output)
    transcript.add("--- end output ---")
    transcript.add(f"exit: {completed.returncode}")
    if completed.returncode != 0:
        tail = " | ".join(output.strip().splitlines()[-3:]) or "no output"
        return False, f"route probe exited {completed.returncode}: {tail}"

    payload = None
    for line in reversed(output.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            return False, f"route probe output is not JSON: {line[:160]}"
        break
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        return False, "route probe did not return a messages list"

    problems: list[str] = []
    messages = payload["messages"]
    expected_roles = ["user", "assistant", "tool_result", "assistant"]
    if [m.get("role") for m in messages] != expected_roles:
        problems.append(f"roles are {[m.get('role') for m in messages]}")
    if not all("tool_call_id" in message for message in messages):
        problems.append("at least one message lacks the tool_call_id key")
    else:
        expected_ids = [None, None, "call_1", None]
        actual_ids = [message.get("tool_call_id") for message in messages]
        if actual_ids != expected_ids:
            problems.append(f"tool_call_id values are {actual_ids}, not {expected_ids}")
    call = {"id": "call_1", "name": "file_read", "arguments": {"path": "README.md"}}
    if len(messages) > 1:
        assistant = messages[1]
        if assistant.get("tool_calls") != [call]:
            problems.append(f"tool_calls is {assistant.get('tool_calls')!r}, not [{call!r}]")
    if problems:
        return False, "; ".join(problems)
    return True, ""


def run_flutter(root: Path, transcript: Transcript) -> tuple[str, int | None]:
    """Run the demo test in <root>/mobile; return output and exit code (None if flutter missing)."""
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
        description="Demo of reconstructed history tool cards (#279) on the lib surface.",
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
        "--python",
        default=None,
        help="the Python interpreter used for the AC-1 route probe",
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
    python = resolve_python(args.python, root)

    header = ["demo mobile-history-tool-cards — reconstructed history tool cards (#279)"]
    if args.transcript_label:
        header.append(f"label: {args.transcript_label}")
    header.append(f"root: {root}")
    header.append(f"python: {python}")
    header.append(f"utc: {started}")
    transcript = Transcript(out, header)

    failed: list[str] = []
    try:
        ac1_ok, ac1_detail = run_ac1(root, python, transcript)
        if ac1_ok:
            emit(transcript, ac_line(1, "ok"))
        else:
            failed.append("AC-1")
            emit(transcript, ac_line(1, "FAILED", ac1_detail))

        output, returncode = run_flutter(root, transcript)
        for criterion in range(2, 9):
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
