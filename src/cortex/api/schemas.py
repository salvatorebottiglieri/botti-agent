"""Request/Response schemas for the API."""

from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

# ─── Auth Schemas ──────────────────────────────────────────────────────────────


class TokenCreateRequest(BaseModel):
    """Request to create a new API token."""

    name: str = Field(..., description="Name for this token")


class TokenResponse(BaseModel):
    """Response with the created token."""

    token: str = Field(..., description="The API token (shown only once)")
    name: str
    created_at: datetime


class TokenListItem(BaseModel):
    """Token info for listing (no secret)."""

    id: UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None = None
    revoked: bool = False


# ─── Chat Schemas ─────────────────────────────────────────────────────────────


class ChatRequest(BaseModel):
    """Request for chat completion."""

    message: str = Field(..., description="User message", min_length=1)
    session_id: UUID | None = Field(None, description="Existing session ID")
    mode: Literal["chat", "goal"] = Field("chat", description="Execution mode")
    max_iterations: int | None = Field(None, description="Max iterations (default: 20)")
    stream: bool = Field(
        True,
        description=(
            "Stream the response token-by-token (SSE endpoint only). When False, "
            "the response text arrives as a single text event."
        ),
    )


class ChatResponse(BaseModel):
    """Response from chat completion.

    ``conversation_id``, ``thread_id`` and ``run_id`` are additive sessionless
    correlation ids; legacy single-session clients ignore the extra fields.
    """

    session_id: UUID
    conversation_id: UUID | None = None
    thread_id: UUID | None = None
    run_id: UUID | None = None
    message: str
    iterations: int = 0
    tools_used: list[str] = Field(default_factory=list)


# ─── Session Schemas ──────────────────────────────────────────────────────────


class MessageCreate(BaseModel):
    """Create a message in a session."""

    role: Literal["user", "assistant", "tool_result"] = Field(..., description="Message role")
    content: str = Field(..., description="Message content", min_length=1)
    tool_calls: list[dict[str, Any]] | None = Field(None, description="Tool calls if any")


class SessionCreateRequest(BaseModel):
    """Request to create a session."""

    trace_enabled: bool = Field(
        False, description="Enable loop-trace capture for this session"
    )


class SessionResponse(BaseModel):
    """Session with its messages."""

    id: UUID
    state: str
    created_at: datetime
    last_activity_at: datetime
    ended_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    trace_enabled: bool = Field(
        False, description="Whether loop-trace capture is enabled"
    )


class SessionWithMessages(BaseModel):
    """Session with full conversation history."""

    session: SessionResponse
    messages: list["MessageResponse"]


class MessageResponse(BaseModel):
    """A message in a conversation."""

    id: UUID
    role: str
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    created_at: datetime


# ─── Conversation Schemas ─────────────────────────────────────────────────────


class ConversationResponse(BaseModel):
    """The single conversation identity."""

    id: UUID
    title: str
    created_at: datetime


class ConversationMessageResponse(BaseModel):
    """One message inside a visible conversation turn."""

    id: UUID
    role: str
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    created_at: datetime


class ConversationTurnResponse(BaseModel):
    """One visible turn grouped by (thread, run)."""

    thread_id: UUID
    run_id: UUID | None = None
    thread_kind: str
    started_at: datetime
    messages: list[ConversationMessageResponse] = Field(default_factory=list)


class ConversationPageResponse(BaseModel):
    """A chronological page of the single conversation."""

    conversation: ConversationResponse
    turns: list[ConversationTurnResponse] = Field(default_factory=list)
    next_before: datetime | None = None


class ConversationPendingConsent(BaseModel):
    """The answerable pending consent across the conversation's threads."""

    conversation_id: UUID
    thread_id: UUID
    session_id: UUID
    run_id: UUID | None = None
    tool_name: str
    tool_call_id: str
    question: str
    options: list[str]


# ─── Debug Schemas ───────────────────────────────────────────────────────────


class DebugThreadSummaryResponse(BaseModel):
    """One hidden thread in the debug read model."""

    id: UUID
    conversation_id: UUID
    kind: str
    state: str
    title: str = ""
    summary: str | None = None
    message_count: int = 0
    run_count: int = 0
    last_activity_at: datetime
    created_at: datetime


class DebugThreadPageResponse(BaseModel):
    """Searchable/filterable hidden-thread page."""

    items: list[DebugThreadSummaryResponse] = Field(default_factory=list)
    next_before: datetime | None = None


class DebugRunResponse(BaseModel):
    """The Run record exposed by the debug API."""

    id: UUID
    conversation_id: UUID
    thread_id: UUID
    kind: str
    status: str
    stop_reason: str | None = None
    goal_id: UUID | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    latency_ms: int | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DebugThreadMessageResponse(BaseModel):
    """One hidden-thread message (internal transcript) with thread/run ids."""

    id: UUID
    thread_id: UUID
    run_id: UUID | None = None
    role: str
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    created_at: datetime


class DebugThreadDetailResponse(BaseModel):
    """A hidden thread's summary, newest-first runs and paginated messages."""

    thread: DebugThreadSummaryResponse
    runs: list[DebugRunResponse] = Field(default_factory=list)
    messages: list[DebugThreadMessageResponse] = Field(default_factory=list)


class DebugEventResponse(BaseModel):
    """One ordered structured debug event."""

    id: int
    run_id: UUID
    conversation_id: UUID
    thread_id: UUID
    seq: int
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class DebugEventPageResponse(BaseModel):
    """One ordered page of a run's debug events."""

    events: list[DebugEventResponse] = Field(default_factory=list)
    next_after_seq: int | None = None


class DebugRunResponseEnvelope(BaseModel):
    """Run detail response wrapper."""

    run: DebugRunResponse


# ─── Goal Schemas ─────────────────────────────────────────────────────────────


class GoalCreateRequest(BaseModel):
    """Request to create a goal."""

    description: str = Field(..., description="Goal description", min_length=1)
    priority: Literal["low", "normal", "high"] = Field("normal", description="Priority")
    deadline: datetime | None = Field(None, description="Optional deadline")


class GoalResponse(BaseModel):
    """Response for a goal."""

    id: UUID
    description: str
    status: str
    priority: str
    created_at: float | None = None
    started_at: float | None = None
    completed_at: float | None = None
    error: str | None = None
    steps: list["GoalStepResponse"] = Field(default_factory=list)


class GoalStepResponse(BaseModel):
    """A step within a goal."""

    step_number: int
    action: str
    result: str | None = None
    error: str | None = None


class GoalResultResponse(BaseModel):
    """Result of goal execution."""

    goal_id: UUID
    success: bool
    message: str
    iterations: int = 0
    error: str | None = None


# ─── Minion Schemas ───────────────────────────────────────────────────────────


class MinionResponse(BaseModel):
    """Minion info."""

    id: UUID
    minion_id: str
    minion_type: str
    minion_version: str | None = None
    registered_at: datetime
    last_heartbeat_at: datetime | None = None
    last_known_ip: str | None = None
    state: str = "unknown"
    metadata: dict[str, Any] = Field(default_factory=dict)


class MinionTokenRequest(BaseModel):
    """Request to generate a minion token."""

    name: str = Field(..., description="Token name/description")


class MinionTokenResponse(BaseModel):
    """Response with minion token."""

    token: str
    minion_id: str
    created_at: datetime


class MinionConfigRequest(BaseModel):
    """Request to push config to a minion."""

    config: dict[str, Any] = Field(..., description="Configuration to push")


# ─── Health Schemas ───────────────────────────────────────────────────────────


class HealthStatus(BaseModel):
    """Health status of a component."""

    status: Literal["healthy", "unhealthy", "unknown"]
    latency_ms: float | None = None
    error: str | None = None


class HealthResponse(BaseModel):
    """Overall health response."""

    status: Literal["healthy", "unhealthy"]
    components: dict[str, HealthStatus] = Field(default_factory=dict)
    version: str
    timestamp: datetime


# ─── Error Schemas ───────────────────────────────────────────────────────────


class ErrorResponse(BaseModel):
    """Standard error response."""

    error: str = Field(..., description="Error type")
    detail: str = Field(..., description="Error details")


# ─── Admin Config Schemas ────────────────────────────────────────────────────


class ConfigUpdateRequest(BaseModel):
    """Allowlisted configuration changes keyed by ``<section>.<key>``."""

    changes: dict[str, Any] = Field(
        ..., description="Map of <section>.<key> to the new JSON value"
    )


# ─── Notification Schemas ────────────────────────────────────────────────────


class PushSubscriptionRequest(BaseModel):
    """Register one device's UnifiedPush endpoint; upserted by endpoint."""

    endpoint: str = Field(..., description="Absolute http/https UnifiedPush endpoint URL")
    device_label: str | None = Field(
        None, max_length=120, description="Optional human-readable device label"
    )

    @field_validator("endpoint")
    @classmethod
    def _validate_endpoint(cls, value: str) -> str:
        if len(value) > 2048:
            raise ValueError("endpoint must be at most 2048 characters")
        if not value or any(character.isspace() for character in value):
            raise ValueError("endpoint must be a URL without whitespace")
        try:
            parsed = urlsplit(value)
            hostname = parsed.hostname
        except ValueError as exc:
            raise ValueError("endpoint must be an absolute http or https URL") from exc
        if parsed.scheme not in ("http", "https") or not hostname:
            raise ValueError("endpoint must be an absolute http or https URL")
        return value


class PushSubscriptionResponse(BaseModel):
    """A stored push subscription row."""

    id: UUID
    endpoint: str
    device_label: str | None = None
    created_at: datetime
    updated_at: datetime


class PendingConsentResponse(BaseModel):
    """The answerable pending consent for a session, read-only."""

    session_id: UUID
    tool_name: str
    tool_call_id: str
    question: str
    options: list[str]


# Update forward references
SessionWithMessages.model_rebuild()
GoalResponse.model_rebuild()
