"""Cortex Sessions Module.

Provides session, message and conversation/thread storage for conversation
history.
"""

from cortex.sessions.interfaces import SessionRepository, ThreadRepository
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Conversation,
    ConversationMessage,
    ConversationPage,
    ConversationTurn,
    Message,
    MessageRole,
    Session,
    SessionState,
    SessionWithMessages,
    Thread,
    ThreadKind,
    ThreadPage,
)
from cortex.sessions.repository import (
    PostgresSessionRepository,
    PostgresThreadRepository,
)

__all__ = [
    # Models
    "DEFAULT_CONVERSATION_ID",
    "Conversation",
    "ConversationMessage",
    "ConversationTurn",
    "ConversationPage",
    "Session",
    "SessionState",
    "Message",
    "MessageRole",
    "SessionWithMessages",
    "Thread",
    "ThreadKind",
    "ThreadPage",
    # Interfaces
    "SessionRepository",
    "ThreadRepository",
    # Implementations
    "PostgresSessionRepository",
    "PostgresThreadRepository",
]
