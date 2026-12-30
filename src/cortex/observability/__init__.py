"""Cortex Observability Module.

Owns ``runs`` and the structured ``debug_events`` seam. The published surface is
the Run lifecycle (``ObservabilityService``), its models and repositories.
``loop_events`` belongs to ``cortex.trace`` and is never mixed with this module.
"""

from cortex.observability.interfaces import DebugEventRepository, RunRepository
from cortex.observability.models import (
    DebugEvent,
    DebugEventType,
    RetentionPolicy,
    RetentionReport,
    Run,
    RunKind,
    RunStatus,
)
from cortex.observability.repository import PostgresRunRepository
from cortex.observability.service import (
    ObservabilityService,
    run_retention_cleanup,
)

__all__ = [
    # Models
    "DebugEvent",
    "DebugEventType",
    "RetentionPolicy",
    "RetentionReport",
    "Run",
    "RunKind",
    "RunStatus",
    # Interfaces
    "DebugEventRepository",
    "RunRepository",
    # Service and implementation
    "ObservabilityService",
    "PostgresRunRepository",
    "run_retention_cleanup",
]
