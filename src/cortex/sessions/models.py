"""Session, Conversation, Thread and Message data models."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

#: The deterministic identity of the one Conversation per installation.
DEFAULT_CONVERSATION_ID = UUID("00000000-0000-0000-0000-000000000001")


class SessionState(StrEnum):
    """Session lifecycle states."""
    CREATED = "created"
    ACTIVE = "active"
    IDLE = "idle"
    ENDED = "ended"


class ThreadKind(StrEnum):
    """The base kinds of hidden threads stored in the sessions table."""
    MAIN = "main"
    TOPIC = "topic"
    GOAL = "goal"
    BACKGROUND = "background"
    LEGACY = "legacy"


class MessageRole(StrEnum):
    """Message sender roles."""
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL_RESULT = "tool_result"


class Conversation(BaseModel):
    """The single visible conversation of an installation."""
    id: UUID = Field(default=DEFAULT_CONVERSATION_ID)
    title: str = "Cortex"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = Field(default_factory=dict)


class Message(BaseModel):
    """A single message in a conversation."""
    id: UUID = Field(default_factory=uuid4)
    session_id: UUID
    role: MessageRole
    content: str
    tool_calls: list[dict[str, Any]] | None = None  # Serialized tool calls
    tool_call_id: str | None = None  # For TOOL_RESULT messages: the call being answered
    run_id: UUID | None = None  # The run that produced the message; null on legacy rows
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = ConfigDict(use_enum_values=True)


class Session(BaseModel):
    """A conversation session; extended as the hidden thread row."""
    id: UUID = Field(default_factory=uuid4)
    state: SessionState = SessionState.CREATED
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_activity_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    ended_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Opt-in loop-trace capture (issue #111). Default false keeps sessions
    # created before/without the flag untraced.
    trace_enabled: bool = False
    # Sessionless conversation thread fields (issue #285). The defaults mirror
    # the migration's DB defaults so pre-existing sessions read as linked legacy
    # threads without any change to the old session surface.
    conversation_id: UUID = DEFAULT_CONVERSATION_ID
    kind: ThreadKind = ThreadKind.LEGACY
    title: str = ""
    summary: str | None = None
    summary_through_message_id: UUID | None = None
    # Debug read-model counters (optional, populated by the thread repository).
    message_count: int = 0
    run_count: int = 0

    model_config = ConfigDict(use_enum_values=True)


#: A thread is the session row seen through the conversation model (#285).
Thread = Session


class ConversationMessage(BaseModel):
    """One message projected into a visible conversation turn."""
    id: UUID
    role: MessageRole
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    created_at: datetime

    model_config = ConfigDict(use_enum_values=True)


class ConversationTurn(BaseModel):
    """A chronologically ordered visible turn grouped by (thread, run)."""
    thread_id: UUID
    run_id: UUID | None = None
    thread_kind: ThreadKind
    started_at: datetime
    messages: list[ConversationMessage] = Field(default_factory=list)

    model_config = ConfigDict(use_enum_values=True)


class ConversationPage(BaseModel):
    """One page of the conversation read model, oldest turn first."""
    conversation: Conversation
    turns: list[ConversationTurn] = Field(default_factory=list)
    next_before: datetime | None = None


class ThreadPage(BaseModel):
    """One page of hidden threads, newest activity first."""
    items: list[Thread] = Field(default_factory=list)
    next_before: datetime | None = None


class SessionWithMessages(BaseModel):
    """Session with its messages."""
    session: Session
    messages: list[Message]
