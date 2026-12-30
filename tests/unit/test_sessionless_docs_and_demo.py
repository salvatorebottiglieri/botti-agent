"""Documentation and delivery artefacts for the sessionless feature (#288, AC-11).

Pins the glossary terms, the architecture/agentic-loop/sessions docs, the ADR
and the API demo covering AC-1..AC-11 of the spec.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "tests" / "app" / "demo" / "sessionless-conversation.py"


def test_context_glossary_defines_the_sessionless_terms() -> None:
    text = (ROOT / "CONTEXT.md").read_text(encoding="utf-8")
    for term in (
        "Conversation",
        "Thread",
        "Run",
        "Debug event",
        "Thread summary",
        "Legacy session",
        "Debug sink",
    ):
        assert term in text, f"CONTEXT.md is missing the term {term!r}"


def test_architecture_documents_debug_api_retention_and_cleanup() -> None:
    text = (ROOT / "docs" / "specs" / "architecture.md").read_text(encoding="utf-8")
    for needle in (
        "/debug/threads",
        "/debug/runs/{run_id}",
        "/debug/runs/{run_id}/events",
        "debug:cleanup",
        "hidden_transcript_retention_days",
        "debug_event_retention_days",
        "debug_events",
        "observability",
    ):
        assert needle in text, f"architecture.md is missing {needle!r}"


def test_agentic_loop_documents_the_sessionless_debug_seam() -> None:
    text = (ROOT / "docs" / "specs" / "agentic-loop.md").read_text(encoding="utf-8")
    for needle in ("DebugSink", "run_context", "RunContext", "debug event", "sessionless"):
        assert needle.lower() in text.lower(), f"agentic-loop.md is missing {needle!r}"


def test_sessions_doc_records_hidden_threads_and_compatibility() -> None:
    path = ROOT / "docs" / "specs" / "sessions.md"
    assert path.is_file(), "docs/specs/sessions.md is missing"
    text = path.read_text(encoding="utf-8")
    for needle in (
        "Conversation",
        "Thread",
        "Run",
        "Legacy session",
        "GET /conversation",
        "GET /debug/threads",
        "30 days",
        "7 days",
    ):
        assert needle in text, f"sessions.md is missing {needle!r}"


def test_adr_records_sessionless_model_migration_compatibility_debug_and_retention() -> None:
    path = ROOT / "docs" / "adr" / "0036-sessionless-conversation.md"
    assert path.is_file(), "ADR 0036 is missing"
    text = path.read_text(encoding="utf-8")
    for needle in (
        "## Status",
        "## Context",
        "## Decision",
        "## Alternatives considered",
        "## Consequences",
        "Conversation",
        "Thread",
        "Run",
        "debug seam",
        "retention",
        "migration",
        "compatib",
        "Accetta tutte le raccomandate (Recommended)",
    ):
        assert needle.lower() in text.lower(), f"ADR 0036 is missing {needle!r}"


def test_demo_script_covers_ac_1_to_ac_11_and_runs_green(tmp_path: Path) -> None:
    """The ticket acceptance set is feature-wide AC-1..AC-18; the historical name stays for traceability."""
    assert DEMO.is_file(), "tests/app/demo/sessionless-conversation.py is missing"
    assert DEMO.stat().st_mode & 0o111, "the demo script must be executable"
    source = DEMO.read_text(encoding="utf-8")
    for number in range(1, 19):
        assert f"    {number}: " in source or f"\"{number}\": " in source or f"'{number}': " in source
    out = tmp_path / "demo-run.txt"
    completed = subprocess.run(
        [sys.executable, str(DEMO), "--root", str(ROOT), "--out", str(out)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, (
        completed.stdout
        + "\n--- stderr ---\n"
        + completed.stderr
    )
    lines = completed.stdout.splitlines()
    for number in range(1, 19):
        expected = f"AC-{number} \u2014 "
        matching = [line for line in lines if line.startswith(expected)]
        assert matching, f"demo did not print AC-{number}: {lines}\n{completed.stderr}"
        assert matching[0].endswith("\u2014 ok"), matching[0]
    assert "FAILED" not in completed.stdout, completed.stdout
    assert out.is_file() and out.read_text(encoding="utf-8").strip()
