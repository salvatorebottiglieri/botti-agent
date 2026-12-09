"""The host-side audit trail: one JSON line per decision (L9).

The trail is a convenience, never a failure mode: an unwritable file must not
turn a decision into a crash, and a disabled log writes nothing at all.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from cortex.hostaccess.audit import AuditLog, AuditRecord

RECORD = AuditRecord(
    session_id="session-1",
    tool="shell",
    target="curl https://example.com",
    decision="consented",
    reason="the user approved this call",
)

KEYS = {"ts", "session_id", "tool", "target", "decision", "reason"}


def test_every_decision_is_recorded(tmp_path: Path):
    """One decision, one line, all six keys, the timestamp an ISO-8601 UTC value."""
    path = tmp_path / "audit.jsonl"

    AuditLog(path).record(RECORD)

    lines = path.read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert set(entry) == KEYS
    assert entry["session_id"] == "session-1"
    assert entry["tool"] == "shell"
    assert entry["target"] == "curl https://example.com"
    assert entry["decision"] == "consented"
    assert entry["reason"] == "the user approved this call"
    assert datetime.fromisoformat(entry["ts"]).utcoffset() is not None


def test_the_log_appends_one_line_per_decision(tmp_path: Path):
    """The trail is append-only: the second decision does not rewrite the first."""
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)

    log.record(RECORD)
    log.record(AuditRecord(session_id="s", tool="file_read", target="/x", decision="denied"))

    assert [json.loads(line)["decision"] for line in path.read_text().splitlines()] == [
        "consented",
        "denied",
    ]


def test_the_parent_directory_is_created_on_first_write(tmp_path: Path):
    """A fresh install has no `~/.local/share/cortex`: the first line makes it."""
    path = tmp_path / "nested" / "deeper" / "audit.jsonl"

    AuditLog(path).record(RECORD)

    assert path.exists()


def test_the_disabled_log_writes_nothing(tmp_path: Path):
    """`path=None` is the `--audit -` deployment: nothing on disk."""
    AuditLog(None).record(RECORD)

    assert list(tmp_path.iterdir()) == []


def test_an_unwritable_path_does_not_raise(tmp_path: Path):
    """A write failure is logged and swallowed; the decision still answers."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    path = blocker / "audit.jsonl"

    AuditLog(path).record(RECORD)

    assert not path.exists()
