"""Session and conversation repository interfaces - abstract base classes."""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any
from uuid import UUID

from cortex.sessions.models import (
    Conversation,
    ConversationPage,
    Message,
    MessageRole,
    Session,
    SessionState,
    Thread,
    ThreadPage,
)


class SessionRepository(ABC):
    """
    Abstract interface for session persistence.

    Implementations should handle database operations.
    """

    @abstractmethod
    async def create(self, trace_enabled: bool = False) -> Session:
        """Create a new session.

        trace_enabled opts the session into loop-trace capture (default off);
        the flag persists on the session and round-trips on reads.
        """
        ...

    @abstractmethod
    async def get(self, session_id: UUID) -> Session | None:
        """Get a session by ID."""
        ...

    @abstractmethod
    async def update_state(
        self, session_id: UUID, state: SessionState, ended_at: datetime | None = None
    ) -> Session | None:
        """Update session state."""
        ...

    @abstractmethod
    async def update_activity(self, session_id: UUID) -> None:
        """Update last_activity_at timestamp."""
        ...

    @abstractmethod
    async def add_message(
        self,
        session_id: UUID,
        role: MessageRole,
        content: str,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        run_id: UUID | None = None,
    ) -> Message:
        """Add a message to a session."""
        ...

    @abstractmethod
    async def get_messages(
        self,
        session_id: UUID,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        """Get messages for a session, newest first."""
        ...

    @abstractmethod
    async def list_active(self, limit: int = 10) -> list[Session]:
        """List active sessions, most recent first."""
        ...


class ThreadRepository(ABC):
    """Abstract interface for the conversation and hidden-thread read model."""

    @abstractmethod
    async def get_default_conversation(self) -> Conversation | None:
        """Return the one default Conversation, or None when it is missing."""
        ...

    @abstractmethod
    async def create_thread(
        self,
        conversation_id: UUID,
        *,
        kind: str,
        title: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> Thread:
        """Create a hidden thread linked to the conversation."""
        ...

    @abstractmethod
    async def conversation_turns(
        self,
        conversation_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ConversationPage:
        """Read visible turns (main/topic/legacy) grouped by (thread, run)."""
        ...

    @abstractmethod
    async def search_threads(
        self,
        *,
        q: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ThreadPage:
        """Search/filter all hidden threads of the installation."""
        ...

    @abstractmethod
    async def list_interactive_threads(self, conversation_id: UUID) -> list[Thread]:
        """List non-ended visible threads (main/topic/legacy) of a conversation."""
        ...

    @abstractmethod
    async def get_thread_by_id(self, thread_id: UUID) -> Thread | None:
        """Get a thread by its id, or None when it does not exist."""
        ...

    async def list_threads(self, conversation_id: UUID) -> list[Thread]:
        """List all threads of a conversation, for bounded sibling summaries.

        Defaults to the interactive threads so a legacy implementation stays
        source-compatible; Postgres returns every kind, including goal and
        background threads (their summaries only, never their transcripts).
        """
        return await self.list_interactive_threads(conversation_id)

    async def add_message(
        self,
        session_id: UUID,
        role: MessageRole,
        content: str,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        run_id: UUID | None = None,
    ) -> Message | None:
        """Persist one message in a thread (the main-thread report turn).

        Defaults to None so a read-only test fake stays source-compatible;
        Postgres stores the row in the same ``messages`` table.
        """
        return None

    async def latest_run_id(self, thread_id: UUID) -> UUID | None:
        """The newest message's run id for a thread, or None when absent.

        Used to name the run behind a conversation pending consent; the
        default keeps read-only fakes source-compatible.
        """
        return None

    async def update_summary(
        self,
        thread_id: UUID,
        summary: str,
        summary_through_message_id: UUID | None = None,
    ) -> Thread | None:
        """Persist a bounded thread summary and its message watermark."""
        return None

    async def list_thread_messages(
        self,
        thread_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        """Read one hidden thread's messages for the debug seam.

        Defaults to an empty list so a minimal read-only ThreadRepository fake
        stays source-compatible; Postgres returns the thread's own messages.
        """
        return []

    async def delete_hidden_transcript_messages(self, cutoff: datetime) -> int:
        """Delete hidden goal/background raw transcript rows older than cutoff.

        Visible turns (main/topic/legacy) and thread summaries are never
        touched. Defaults to zero for source-compatible fakes.
        """
        return 0
