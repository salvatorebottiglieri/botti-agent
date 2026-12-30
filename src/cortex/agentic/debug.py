"""Agentic-side debug seam: run context and the structural DebugSink protocol.

The protocol lives in ``cortex.agentic`` so the agentic module never imports
``cortex.observability`` (or ``cortex.execution``). The composition root injects
an object that structurally satisfies ``DebugSink``; a recording failure is
caught by the caller and never alters the turn.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable
from uuid import UUID


@dataclass(frozen=True)
class RunContext:
    """The identifiers of the run a reasoning step belongs to."""

    conversation_id: UUID
    thread_id: UUID
    run_id: UUID


@runtime_checkable
class DebugSink(Protocol):
    """Structural recording endpoint: one call per structured debug event."""

    def record(self, kind: str, payload: dict[str, Any]) -> None: ...
