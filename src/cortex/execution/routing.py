"""Thread routing for sessionless messages (#286).

Order (Q5=A, #287 adds the consent/ask_user deterministic rules first):
1. deterministic default: the conversation's ``main`` thread;
2. the injected small topic-router seam may reuse an existing topic thread or
   create a new titled topic thread;
3. any router failure/unavailable result falls back to ``main`` and marks the
   decision degraded.

Every decision carries source/target thread and reason; the execution layer
records it as a ``thread_routed`` debug event on the new run.
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable
from uuid import UUID

from cortex.sessions import ThreadKind

if TYPE_CHECKING:
    from cortex.agentic.consent import ConsentGate
    from cortex.sessions.interfaces import ThreadRepository
    from cortex.sessions.models import Thread

logger = logging.getLogger(__name__)


@runtime_checkable
class TopicRouter(Protocol):
    """The injected small topic-router seam (may reuse or create a topic)."""

    async def route(
        self,
        conversation_id: UUID,
        user_message: str,
        threads: list[Thread],
    ) -> Any: ...


@dataclass(frozen=True)
class TopicDecision:
    """What an injected topic router may ask the router to reuse or create."""

    thread_id: UUID | None = None
    title: str | None = None
    reason: str = "topic_router"
    thread: Any | None = None


#: Alias kept for callers that call the router result a route.
TopicRoute = TopicDecision


@dataclass(frozen=True)
class RoutingDecision:
    """The resolved target thread plus the auditable reason for choosing it."""

    conversation_id: UUID
    source_thread_id: UUID | None
    target_thread: Thread
    reason: str
    created_thread: bool = False
    degraded: bool = False

    @property
    def target_thread_id(self) -> UUID:
        return self.target_thread.id

    @property
    def thread(self) -> Thread:
        return self.target_thread

    @property
    def thread_id(self) -> UUID:
        return self.target_thread.id

    @property
    def source(self) -> UUID | None:
        return self.source_thread_id

    @property
    def target(self) -> UUID:
        return self.target_thread.id

    def to_event_payload(self) -> dict[str, Any]:
        target_id = str(self.target_thread.id)
        source_id = str(self.source_thread_id) if self.source_thread_id is not None else None
        return {
            "conversation_id": str(self.conversation_id),
            "source_thread_id": source_id,
            "target_thread_id": target_id,
            "from_thread_id": source_id,
            "to_thread_id": target_id,
            "reason": self.reason,
            "created_thread": self.created_thread,
            "degraded": self.degraded,
        }


class ThreadRouter:
    """Injectable router holding the thread repository + topic-router seam."""

    def __init__(
        self,
        threads: ThreadRepository | None = None,
        *,
        thread_repository: ThreadRepository | None = None,
        consent_gate: ConsentGate | None = None,
        topic_router: Any | None = None,
    ) -> None:
        repository = threads or thread_repository
        if repository is None:
            raise TypeError("ThreadRouter requires a thread repository")
        self._threads = repository
        self._consent_gate = consent_gate
        self._topic_router = topic_router

    async def route(
        self, conversation_id: UUID, user_message: str
    ) -> RoutingDecision:
        return await route_sessionless_message(
            conversation_id,
            user_message,
            self._consent_gate,
            self._threads,
            self._topic_router,
        )

    async def route_sessionless_message(
        self, conversation_id: UUID, user_message: str
    ) -> RoutingDecision:
        """Alias for ``route`` matching the module-level function name."""
        return await self.route(conversation_id, user_message)


async def route_sessionless_message(
    conversation_id: UUID,
    user_message: str,
    consent_gate: ConsentGate | None,
    threads: ThreadRepository,
    topic_router: Any | None,
) -> RoutingDecision:
    """Resolve the hidden thread for a sessionless message (deterministic-first).

    Consent/ask_user deterministic routing is added in #287; #286 routes all
    interactive chat to ``main`` unless the injected topic router chooses a
    topic, and always falls back to ``main`` on any router failure.
    """
    _ = consent_gate  # deterministic consent/ask_user routing lands in #287

    try:
        interactive = list(
            await threads.list_interactive_threads(conversation_id)
        )
    except Exception as exc:
        logger.warning(
            "Listing interactive threads for conversation %s failed: %r",
            conversation_id,
            exc,
        )
        # Try the broader thread listing before creating anything; a transient
        # interactive query failure may still resolve the main thread.
        try:
            all_threads = list(await threads.list_threads(conversation_id))
            interactive = [
                thread
                for thread in all_threads
                if str(thread.kind) in ("main", "topic", "legacy")
                and str(thread.state) != "ended"
            ]
        except Exception:
            interactive = []
        if interactive:
            main, created_main = await _ensure_main_thread(
                conversation_id, threads, interactive
            )
            return RoutingDecision(
                conversation_id=conversation_id,
                source_thread_id=main.id,
                target_thread=main,
                reason="thread_list_failed_fallback_main",
                created_thread=created_main,
                degraded=True,
            )
        try:
            main = await threads.create_thread(
                conversation_id, kind="main", title="Main"
            )
        except Exception as create_exc:
            logger.warning(
                "Main-thread fallback creation failed for conversation %s: %r",
                conversation_id,
                create_exc,
            )
            # No thread could be resolved; surface the original failure to the
            # caller rather than routing to a thread that does not exist.
            raise exc from create_exc
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=main.id,
            target_thread=main,
            reason="thread_list_failed_fallback_main",
            created_thread=True,
            degraded=True,
        )

    main, created_main = await _ensure_main_thread(conversation_id, threads, interactive)
    source_id = main.id

    if topic_router is None:
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=source_id,
            target_thread=main,
            reason="default_main_created" if created_main else "deterministic_main",
            created_thread=created_main,
            degraded=False,
        )

    router_threads = [
        thread
        for thread in interactive
        if str(thread.kind) in (ThreadKind.MAIN.value, ThreadKind.TOPIC.value)
    ]
    result, failure_reason, failed = await _invoke_topic_router(
        topic_router, conversation_id, user_message, router_threads
    )
    if failed:
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=source_id,
            target_thread=main,
            reason=failure_reason
            or "topic_router_failed_fallback_main",
            created_thread=False,
            degraded=True,
        )

    if result is None:
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=source_id,
            target_thread=main,
            reason="topic_router_no_match",
            created_thread=False,
            degraded=False,
        )

    resolved = await _resolve_router_result(
        result,
        conversation_id=conversation_id,
        source_id=source_id,
        threads=threads,
        interactive=interactive,
    )
    if resolved is None:
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=source_id,
            target_thread=main,
            reason="topic_router_unknown_thread_fallback_main",
            created_thread=False,
            degraded=True,
        )
    return resolved


async def _ensure_main_thread(
    conversation_id: UUID,
    threads: ThreadRepository,
    interactive: list[Thread],
) -> tuple[Thread, bool]:
    main = next(
        (thread for thread in interactive if str(thread.kind) == ThreadKind.MAIN.value),
        None,
    )
    if main is not None:
        return main, False
    try:
        created = await threads.create_thread(
            conversation_id, kind="main", title="Main"
        )
        return created, True
    except Exception as exc:
        logger.warning(
            "Creating the main thread for conversation %s failed: %r",
            conversation_id,
            exc,
        )
        if interactive:
            return interactive[0], False
        raise


async def _invoke_topic_router(
    topic_router: Any,
    conversation_id: UUID,
    user_message: str,
    interactive: list[Thread],
) -> tuple[Any, str | None, bool]:
    function = getattr(topic_router, "route", None)
    if function is None and callable(topic_router):
        function = topic_router
    if function is None:
        return None, "topic_router_unavailable_fallback_main", True
    try:
        try:
            result = function(
                conversation_id=conversation_id,
                user_message=user_message,
                threads=interactive,
            )
        except TypeError:
            result = function(conversation_id, user_message, interactive)
        if inspect.isawaitable(result):
            result = await result
        return result, None, False
    except Exception as exc:
        logger.warning(
            "Topic router failed for conversation %s; falling back to main: %r",
            conversation_id,
            exc,
        )
        return None, f"topic_router_failed_fallback_main: {exc}", True


async def _resolve_router_result(
    result: Any,
    *,
    conversation_id: UUID,
    source_id: UUID,
    threads: ThreadRepository,
    interactive: list[Thread],
) -> RoutingDecision | None:
    if isinstance(result, RoutingDecision):
        target: Thread | None = result.target_thread
        if getattr(target, "id", None) is None:
            target = await _find_thread(threads, interactive, result.target_thread_id)
            if target is None:
                return None
        if target is None:
            return None
        return RoutingDecision(
            conversation_id=result.conversation_id or conversation_id,
            source_thread_id=result.source_thread_id or source_id,
            target_thread=target,
            reason=result.reason,
            created_thread=result.created_thread,
            degraded=result.degraded,
        )

    # A Thread/Session returned directly by the router.
    if hasattr(result, "id") and hasattr(result, "kind"):
        target = await _find_thread(threads, interactive, result.id) or result
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=source_id,
            target_thread=target,
            reason="topic_router",
            created_thread=False,
            degraded=False,
        )

    # TopicDecision / TopicRoute (also accepts a duck-typed object with fields).
    if isinstance(result, TopicDecision) or (
        hasattr(result, "thread_id") or hasattr(result, "title")
    ):
        explicit_thread = getattr(result, "thread", None)
        if explicit_thread is not None and getattr(explicit_thread, "id", None) is not None:
            found = await _find_thread(threads, interactive, explicit_thread.id)
            target = found or explicit_thread
            return RoutingDecision(
                conversation_id=conversation_id,
                source_thread_id=source_id,
                target_thread=target,
                reason=str(getattr(result, "reason", "topic_router")),
                created_thread=False,
                degraded=False,
            )
        thread_id = getattr(result, "thread_id", None)
        title = getattr(result, "title", None)
        reason = str(getattr(result, "reason", "topic_router"))
        if thread_id is not None:
            target = await _find_thread(threads, interactive, thread_id)
            if target is None:
                return None
            return RoutingDecision(
                conversation_id=conversation_id,
                source_thread_id=source_id,
                target_thread=target,
                reason=reason,
                created_thread=False,
                degraded=False,
            )
        if title:
            created = await _create_topic(threads, conversation_id, str(title))
            if created is None:
                return None
            return RoutingDecision(
                conversation_id=conversation_id,
                source_thread_id=source_id,
                target_thread=created,
                reason=reason,
                created_thread=True,
                degraded=False,
            )
        return None

    if isinstance(result, str) and result.strip():
        created = await _create_topic(threads, conversation_id, result.strip())
        if created is None:
            return None
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=source_id,
            target_thread=created,
            reason="topic_router_created",
            created_thread=True,
            degraded=False,
        )

    if isinstance(result, dict):
        explicit = result.get("thread")
        if explicit is not None:
            target = await _find_thread(threads, interactive, getattr(explicit, "id", None))
            if target is not None:
                return RoutingDecision(
                    conversation_id=conversation_id,
                    source_thread_id=source_id,
                    target_thread=target,
                    reason=str(result.get("reason", "topic_router")),
                    created_thread=False,
                    degraded=False,
                )
        thread_id = result.get("thread_id")
        if thread_id is not None and not isinstance(thread_id, UUID):
            try:
                thread_id = UUID(str(thread_id))
            except ValueError:
                return None
        if thread_id is not None:
            target = await _find_thread(threads, interactive, thread_id)
            if target is None:
                return None
            return RoutingDecision(
                conversation_id=conversation_id,
                source_thread_id=source_id,
                target_thread=target,
                reason=str(result.get("reason", "topic_router")),
                created_thread=False,
                degraded=False,
            )
        title = result.get("title")
        if title:
            created = await _create_topic(threads, conversation_id, str(title))
            if created is None:
                return None
            return RoutingDecision(
                conversation_id=conversation_id,
                source_thread_id=source_id,
                target_thread=created,
                reason=str(result.get("reason", "topic_router_created")),
                created_thread=True,
                degraded=False,
            )
        return None

    target = await _find_thread(threads, interactive, getattr(result, "id", None))
    if target is not None:
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=source_id,
            target_thread=target,
            reason="topic_router",
            created_thread=False,
            degraded=False,
        )
    return None


async def _find_thread(
    threads: ThreadRepository,
    interactive: list[Thread],
    thread_id: UUID | None,
) -> Thread | None:
    if thread_id is None:
        return None
    for thread in interactive:
        if thread.id == thread_id:
            return thread
    try:
        return await threads.get_thread_by_id(thread_id)
    except Exception as exc:
        logger.warning("Looking up routed thread %s failed: %r", thread_id, exc)
        return None


async def _create_topic(
    threads: ThreadRepository, conversation_id: UUID, title: str
) -> Thread | None:
    try:
        return await threads.create_thread(
            conversation_id, kind="topic", title=title
        )
    except Exception as exc:
        logger.warning(
            "Creating topic thread %r in conversation %s failed: %r",
            title,
            conversation_id,
            exc,
        )
        return None
