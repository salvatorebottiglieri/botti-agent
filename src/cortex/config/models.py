"""Pydantic settings models for Cortex configuration.

The root :class:`Settings` is a composition of per-module slices (ADR-0010):
each slice is handed to its consumer by constructor injection, so a module can
be tested with its own config without mutating unrelated ones.
"""

from __future__ import annotations

from pydantic import Field

from cortex.config.access import HostAccessSettings
from cortex.config.app import AppSettings
from cortex.config.base import CortexSettings
from cortex.config.database import DatabaseSettings
from cortex.config.learning import LearningSettings
from cortex.config.llm import LLMSettings, ModelPricing, derive_cost
from cortex.config.logging import LoggingSettings
from cortex.config.mqtt import MQTTSettings
from cortex.config.observability import ObservabilitySettings
from cortex.config.safety import SafetySettings
from cortex.config.tools import ToolsSettings
from cortex.config.trace import TraceSettings

__all__ = [
    "AppSettings",
    "DatabaseSettings",
    "HostAccessSettings",
    "LLMSettings",
    "LearningSettings",
    "LoggingSettings",
    "MQTTSettings",
    "ModelPricing",
    "ObservabilitySettings",
    "SafetySettings",
    "Settings",
    "ToolsSettings",
    "TraceSettings",
    "derive_cost",
]


class Settings(CortexSettings):
    """
    Root settings container for Cortex.

    Holds one instance of each per-module slice. Composed fields read their own
    environment namespace (``DB_``/``DATABASE_``, ``LLM_``, ``MQTT_``, ``APP_``,
    ``LOG_``, ``TRACE_``, ``LEARNING_``, ``TOOLS_``, ``SAFETY_``, ``ACCESS_``) and their own
    ``.env``; pass a slice explicitly to fill a field the environment does not
    supply, e.g. ``Settings(llm={"api_key": ...})`` (see ADR-0019).
    """

    version: str = Field(default="0.1.0")

    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    # ``LLMSettings`` has a required ``api_key`` that the environment supplies,
    # so mypy rejects the bare class as a zero-arg factory. ``model_validate({})``
    # runs the same settings sources (env / .env) and keeps the required-field
    # check, so a missing LLM_API_KEY still raises ValidationError.
    llm: LLMSettings = Field(default_factory=lambda: LLMSettings.model_validate({}))
    mqtt: MQTTSettings = Field(default_factory=MQTTSettings)
    app: AppSettings = Field(default_factory=AppSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    trace: TraceSettings = Field(default_factory=TraceSettings)
    learning: LearningSettings = Field(default_factory=LearningSettings)
    tools: ToolsSettings = Field(default_factory=ToolsSettings)
    safety: SafetySettings = Field(default_factory=SafetySettings)
    access: HostAccessSettings = Field(default_factory=HostAccessSettings)
    observability: ObservabilitySettings = Field(default_factory=ObservabilitySettings)

    def __repr__(self) -> str:
        """Hide sensitive values in repr."""
        return f"Settings(version={self.version!r})"
