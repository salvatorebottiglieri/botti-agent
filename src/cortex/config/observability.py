"""Observability debug retention settings slice (#288)."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import SettingsConfigDict

from cortex.config.base import CortexSettings


class ObservabilitySettings(CortexSettings):
    """Retention windows for the debug seam (env namespace ``OBSERVABILITY_``).

    Visible conversation turns and thread summaries stay until owner deletion;
    hidden goal/background raw transcripts default to 30 days and structured
    debug events default to 7 days. Both windows are configurable here and used
    by ``cortex debug:cleanup``.
    """

    model_config = SettingsConfigDict(env_prefix="OBSERVABILITY_")

    hidden_transcript_retention_days: int = Field(
        default=30,
        ge=1,
        description="Days hidden goal/background raw transcript messages are kept; "
        "older rows are deleted by `cortex debug:cleanup`",
    )
    debug_event_retention_days: int = Field(
        default=7,
        ge=1,
        description="Days structured debug_events rows are kept; older rows are "
        "deleted by `cortex debug:cleanup`",
    )
