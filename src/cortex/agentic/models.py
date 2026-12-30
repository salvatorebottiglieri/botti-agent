"""Agentic core models."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any
from uuid import UUID

from cortex.agentic.debug import DebugSink as DebugSink
from cortex.agentic.debug import RunContext as RunContext
from cortex.shared.bundle import MemoryContext

if TYPE_CHECKING:
    from cortex.llm.models import UsageStats
    from cortex.sessions.models import Message
    from cortex.tools.interfaces import ToolCall, ToolDefinition


class DecisionType(Enum):
    """Types of decisions the agent can make."""
    RESPOND = "respond"           # Done, return text to user
    EXECUTE_TOOLS = "execute_tools"  # Execute tools, continue loop
    # Clarification is no longer a decision type — the model asks the user by
    # calling the ask_user tool, handled as an EXECUTE_TOOLS turn.


class Mode(Enum):
    """Execution mode for the agent."""
    CHAT = "chat"         # Interactive conversation
    GOAL = "goal"         # Background task execution


@dataclass
class Decision:
    """
    Represents a decision made by the reasoning engine.

    Attributes:
        decision_type: What type of decision was made
        text: Text response (for RESPOND)
        tool_calls: Tools to execute (for EXECUTE_TOOLS)
        reasoning: Explanation of why this decision was made
        usage: Token usage of the reasoning call that produced this decision
    """
    decision_type: DecisionType
    text: str | None = None
    tool_calls: list[ToolCall] | None = None
    reasoning: str = ""
    usage: UsageStats | None = None

    @classmethod
    def respond(cls, text: str, reasoning: str = "", usage: UsageStats | None = None) -> Decision:
        """Create a RESPOND decision."""
        return cls(
            decision_type=DecisionType.RESPOND,
            text=text,
            reasoning=reasoning,
            usage=usage,
        )

    @classmethod
    def execute_tools(cls, tool_calls: list[ToolCall], reasoning: str = "", usage: UsageStats | None = None) -> Decision:
        """Create an EXECUTE_TOOLS decision."""
        return cls(
            decision_type=DecisionType.EXECUTE_TOOLS,
            tool_calls=tool_calls,
            reasoning=reasoning,
            usage=usage,
        )


@dataclass
class GoalContext:
    """Context for goal-oriented mode."""
    goal_id: UUID
    description: str
    priority: str = "normal"
    steps_completed: list[str] = field(default_factory=list)
    deadline: Any | None = None


@dataclass
class ContextBlock:
    """One entry of the context manifest: source, size, truncation and reason."""

    name: str
    source: str = ""
    item_count: int = 0
    chars: int = 0
    truncated: bool = False
    drop_reason: str | None = None

    @property
    def count(self) -> int:
        """Alias for item_count (size vocabulary used by the manifest)."""
        return self.item_count

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "item_count": self.item_count,
            "count": self.item_count,
            "chars": self.chars,
            "truncated": self.truncated,
            "drop_reason": self.drop_reason,
        }

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)


@dataclass
class ContextManifest:
    """Every block assembled for a step, with every drop/truncation named."""

    blocks: list[ContextBlock] = field(default_factory=list)
    degraded_dimensions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "blocks": [block.to_dict() for block in self.blocks],
            "degraded_dimensions": list(self.degraded_dimensions),
        }

    def names(self) -> list[str]:
        return [block.name for block in self.blocks]

    def get(self, name: str) -> ContextBlock | None:
        return next((block for block in self.blocks if block.name == name), None)

    def __iter__(self) -> Iterator[ContextBlock]:
        return iter(self.blocks)

    def __len__(self) -> int:
        return len(self.blocks)

    def __getitem__(self, key: int | str) -> ContextBlock:
        if isinstance(key, int):
            return self.blocks[key]
        block = self.get(key)
        if block is None:
            raise KeyError(key)
        return block


@dataclass
class Context:
    """
    All context needed for LLM reasoning.

    Assembled by ContextBuilder before each reasoning step. Everything the
    Memory Module contributes (facts, personality, ambient, degraded flags)
    lives behind the single `memory: MemoryContext` field so Memory's seam
    has one shape on both producer and consumer sides.
    """
    session_id: UUID
    conversation: list[Message] = field(default_factory=list)
    tools: list[ToolDefinition] = field(default_factory=list)
    memory: MemoryContext = field(default_factory=lambda: MemoryContext())
    goal: GoalContext | None = None
    manifest: ContextManifest = field(default_factory=ContextManifest)
    thread_summary: str | None = None
    sibling_summaries: list[str] = field(default_factory=list)
    main_continuity: list[Message] = field(default_factory=list)
    system_context: list[str] = field(default_factory=list)

    @property
    def blocks(self) -> list[ContextBlock]:
        """The manifest blocks as a plain list."""
        return self.manifest.blocks


@dataclass
class ChatResponse:
    """Response from a chat interaction."""
    message: str
    iterations: int = 0
    tools_used: list[str] = field(default_factory=list)
    session_id: UUID | None = None
    usage: UsageStats | None = None
    latency_ms: float | None = None
    notice: str | None = None

    @property
    def tool_names(self) -> list[str]:
        """Get names of tools that were used."""
        return self.tools_used


@dataclass
class GoalResult:
    """Result of a goal execution."""
    goal_id: UUID
    success: bool
    message: str
    iterations: int = 0
    steps_completed: list[str] = field(default_factory=list)
    error: str | None = None


class MaxIterationsError(Exception):
    """Raised when the agent loop exceeds max iterations."""

    def __init__(self, max_iterations: int):
        self.max_iterations = max_iterations
        super().__init__(f"Agent loop exceeded {max_iterations} iterations")
