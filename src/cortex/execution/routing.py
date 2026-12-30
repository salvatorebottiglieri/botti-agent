"""Thread routing for sessionless messages (#286/#287).

Order (Q5=A, #287 adds the consent/ask_user deterministic rules first):
1. an answerable pending consent + a consent answer routes to the owning thread;
2. an ask_user reply routes to the thread whose latest run waits on ask_user;
3. deterministic default: the conversation's ``main`` thread;
4. the injected small topic-router seam may reuse an existing topic thread or
   create a new titled topic thread;
5. any router failure/unavailable result falls back to ``main`` and marks the
   decision degraded.

Every decision carries source/target thread and reason; the execution layer
records it as a ``thread_routed`` debug event on the new run.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol, cast, runtime_checkable
from uuid import UUID

from cortex.sessions import ThreadKind
from cortex.shared.access import parse_consent_reply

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
        run_repository: Any | None = None,
        ask_user_waits: dict[UUID, UUID] | None = None,
    ) -> None:
        repository = threads or thread_repository
        if repository is None:
            raise TypeError("ThreadRouter requires a thread repository")
        self._threads = repository
        self._consent_gate = consent_gate
        self._topic_router = topic_router
        self._run_repository = run_repository
        self._ask_user_waits = ask_user_waits

    async def route(
        self, conversation_id: UUID, user_message: str
    ) -> RoutingDecision:
        return await route_sessionless_message(
            conversation_id,
            user_message,
            self._consent_gate,
            self._threads,
            self._topic_router,
            run_repository=self._run_repository,
            ask_user_waits=self._ask_user_waits,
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
    *,
    run_repository: Any | None = None,
    ask_user_waits: dict[UUID, UUID] | None = None,
) -> RoutingDecision:
    """Resolve the hidden thread for a sessionless message (deterministic-first).

    Consent/ask_user waits are checked before the deterministic main default
    and the injected topic router; any router failure still falls back to main.
    """
    try:
        interactive = _interactive_only(
            list(await threads.list_interactive_threads(conversation_id))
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
                if str(thread.kind) in ("main", "topic", "legacy") and str(thread.state) != "ended"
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

    main_existing = next(
        (thread for thread in interactive if str(thread.kind) == ThreadKind.MAIN.value),
        None,
    )

    # Rule 1: a consent answer routes to the thread holding the answerable
    # pending consent, before any topic logic.
    if consent_gate is not None and parse_consent_reply(user_message) is not None:
        owner = _find_consent_thread_in(interactive, consent_gate)
        if owner is not None:
            return RoutingDecision(
                conversation_id=conversation_id,
                source_thread_id=(main_existing.id if main_existing is not None else owner.id),
                target_thread=owner,
                reason="pending_consent",
            )

    # Rule 2: an answer to a question routes to the interactive thread whose
    # latest run is waiting on ask_user (and was not answered by a newer run).
    waiting = await find_ask_user_thread(
        conversation_id,
        threads,
        run_repository=run_repository,
        ask_user_waits=ask_user_waits,
        threads_list=interactive,
    )
    if waiting is not None:
        return RoutingDecision(
            conversation_id=conversation_id,
            source_thread_id=(main_existing.id if main_existing is not None else waiting.id),
            target_thread=waiting,
            reason="ask_user_waiting",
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


async def ensure_main_thread(
    threads: ThreadRepository,
    conversation_id: UUID,
) -> Thread:
    """Return the conversation's visible main thread, creating it if absent."""
    interactive = await _list_interactive_threads(threads, conversation_id)
    main, _created = await _ensure_main_thread(conversation_id, threads, interactive)
    return main


async def ensure_goal_thread(
    threads: ThreadRepository,
    conversation_id: UUID,
    goal: Any,
) -> Thread:
    """The hidden ``goal`` thread a goal runs in (#287).

    Found again by the goal's id when the thread metadata carries it, else by
    the goal's derived title among the conversation's hidden goal threads, so a
    resumed goal keeps its thread; otherwise a new active goal thread is created.
    """
    description = str(getattr(goal, "description", "") or "").strip()
    title = description or "Goal"
    goal_id = getattr(goal, "id", None)
    finder = getattr(threads, "find_thread_by_goal", None)
    if callable(finder) and goal_id is not None:
        try:
            existing = finder(conversation_id, goal_id)
            if inspect.isawaitable(existing):
                existing = await existing
            if existing is not None:
                return cast("Thread", existing)
        except Exception as exc:
            logger.warning("Finding the goal thread for goal %s failed: %r", goal_id, exc)
    for thread in await _list_all_threads(threads, conversation_id):
        if str(thread.kind) != ThreadKind.GOAL.value:
            continue
        metadata = getattr(thread, "metadata", None) or {}
        stored_goal = metadata.get("goal_id") if isinstance(metadata, dict) else None
        if goal_id is not None and stored_goal is not None:
            if str(stored_goal) == str(goal_id):
                return thread
    create_kwargs: dict[str, Any] = {
        "kind": ThreadKind.GOAL.value,
        "title": title,
    }
    metadata_payload = {"goal_id": str(goal_id)} if goal_id is not None else None
    if metadata_payload is not None:
        parameters: Mapping[str, inspect.Parameter]
        try:
            parameters = inspect.signature(threads.create_thread).parameters
        except (TypeError, ValueError):
            parameters = {}
        if "metadata" in parameters or any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        ):
            create_kwargs["metadata"] = metadata_payload
    created = await threads.create_thread(conversation_id, **create_kwargs)
    if created is None:
        raise RuntimeError("goal thread creation returned no thread")
    if metadata_payload is not None:
        thread_metadata = getattr(created, "metadata", None)
        if isinstance(thread_metadata, dict):
            thread_metadata.setdefault("goal_id", metadata_payload["goal_id"])
    return created


async def ensure_background_thread(
    threads: ThreadRepository,
    conversation_id: UUID,
    description: str,
) -> Thread:
    """The hidden ``background`` thread for one background run (#287)."""
    title = str(description or "").strip() or "Background task"
    created = await threads.create_thread(
        conversation_id, kind=ThreadKind.BACKGROUND.value, title=title
    )
    if created is None:
        raise RuntimeError("background thread creation returned no thread")
    return created


async def find_consent_thread(
    conversation_id: UUID,
    threads: ThreadRepository,
    consent_gate: ConsentGate,
) -> Thread | None:
    """The interactive thread holding the answerable pending consent.

    When several threads have an answerable pending, the one with the earliest
    ``expires_at`` wins (the human has least time left to answer it).
    """
    interactive = await _list_interactive_threads(threads, conversation_id)
    return _find_consent_thread_in(interactive, consent_gate)


def _find_consent_thread_in(interactive: list[Thread], consent_gate: ConsentGate) -> Thread | None:
    earliest: tuple[float, Thread] | None = None
    for thread in interactive:
        try:
            pending = consent_gate.pending_consent(thread.id)
        except Exception as exc:
            logger.warning("Reading pending consent for thread %s failed: %r", thread.id, exc)
            continue
        if pending is None:
            continue
        expires = getattr(pending, "expires_at", None)
        expires_at = float(expires) if expires is not None else float("inf")
        if earliest is None or expires_at < earliest[0]:
            earliest = (expires_at, thread)
    return None if earliest is None else earliest[1]


async def find_ask_user_thread(
    conversation_id: UUID,
    threads: ThreadRepository,
    *,
    run_repository: Any | None = None,
    ask_user_waits: dict[UUID, UUID] | None = None,
    threads_list: list[Thread] | None = None,
) -> Thread | None:
    """The interactive thread whose latest run is waiting on ``ask_user``.

    The latest run per interactive thread is read from an injected run
    repository when available (or from a thread repository that exposes runs),
    with the execution module's in-process wait map as a fast local source.
    A newer run (e.g. after the reply was answered) replaces the wait.
    """
    interactive = (
        list(threads_list)
        if threads_list is not None
        else await _list_interactive_threads(threads, conversation_id)
    )
    by_id = {thread.id: thread for thread in interactive}

    # The in-process wait map is cleared as soon as its reply is routed, so a
    # present entry is authoritative when the thread is interactive.
    if ask_user_waits:
        waiting_id = ask_user_waits.get(conversation_id)
        if waiting_id is not None and waiting_id in by_id:
            return by_id[waiting_id]

    waiting: list[tuple[float, Thread]] = []
    for thread in interactive:
        latest = await _latest_run_for_thread(run_repository, threads, thread.id)
        if latest is not None:
            if _is_ask_user_wait(latest):
                waiting.append((_run_sort_key(latest), thread))
            continue
        metadata = getattr(thread, "metadata", None) or {}
        if isinstance(metadata, dict) and (
            metadata.get("awaiting") == "ask_user"
            or metadata.get("stop_reason") == "ask_user"
            or metadata.get("awaiting_ask_user") is True
        ):
            waiting.append((_thread_activity_key(thread), thread))
    if not waiting:
        return None
    return max(waiting, key=lambda item: item[0])[1]


async def _latest_run_for_thread(
    run_repository: Any | None,
    threads: ThreadRepository,
    thread_id: UUID,
) -> Any | None:
    sources: list[Any] = [source for source in (run_repository, threads) if source is not None]
    for source in sources:
        for name in ("latest_run_for_thread", "latest_run", "get_latest_run"):
            method = getattr(source, name, None)
            if not callable(method):
                continue
            try:
                result = method(thread_id)
                if inspect.isawaitable(result):
                    result = await result
            except Exception as exc:
                logger.warning("Reading latest run for thread %s failed: %r", thread_id, exc)
                continue
            if result is not None:
                return result
        for name in ("list_runs_for_thread", "list_runs"):
            method = getattr(source, name, None)
            if not callable(method):
                continue
            runs: Any = None
            try:
                runs = method(thread_id)
                if inspect.isawaitable(runs):
                    runs = await runs
            except TypeError:
                try:
                    runs = method(thread_id=thread_id)
                    if inspect.isawaitable(runs):
                        runs = await runs
                except Exception as exc:
                    logger.warning("Listing runs for thread %s failed: %r", thread_id, exc)
                    continue
            except Exception as exc:
                logger.warning("Listing runs for thread %s failed: %r", thread_id, exc)
                continue
            values = list(runs or [])
            if values:
                return max(values, key=_run_sort_key)
    return None


def _is_ask_user_wait(run: Any) -> bool:
    if str(getattr(run, "stop_reason", "") or "") == "ask_user":
        return True
    if str(getattr(run, "status", "") or "") in ("waiting_user", "ask_user"):
        return True
    metadata = getattr(run, "metadata", None) or {}
    return isinstance(metadata, dict) and (
        metadata.get("awaiting") == "ask_user" or metadata.get("stop_reason") == "ask_user"
    )


def _run_sort_key(run: Any) -> float:
    for attribute in ("created_at", "started_at"):
        value = getattr(run, attribute, None)
        if isinstance(value, datetime):
            return value.timestamp()
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
    return 0.0


def _thread_activity_key(thread: Any) -> float:
    for attribute in ("last_activity_at", "created_at"):
        value = getattr(thread, attribute, None)
        if isinstance(value, datetime):
            return value.timestamp()
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
    return 0.0


def _interactive_only(threads: list[Thread]) -> list[Thread]:
    """Keep the visible, non-ended interactive kinds (main/topic/legacy)."""
    return [
        thread
        for thread in threads
        if str(getattr(thread, "kind", "legacy")) in ("main", "topic", "legacy")
        and str(getattr(thread, "state", "active")) != "ended"
    ]


async def _list_interactive_threads(
    threads: ThreadRepository, conversation_id: UUID
) -> list[Thread]:
    try:
        return _interactive_only(
            list(await threads.list_interactive_threads(conversation_id))
        )
    except Exception as exc:
        logger.warning(
            "Listing interactive threads for conversation %s failed: %r",
            conversation_id,
            exc,
        )
    try:
        all_threads = list(await threads.list_threads(conversation_id))
    except Exception:
        return []
    return _interactive_only(all_threads)


async def _list_all_threads(threads: ThreadRepository, conversation_id: UUID) -> list[Thread]:
    try:
        return list(await threads.list_threads(conversation_id))
    except Exception as exc:
        logger.warning(
            "Listing all threads for conversation %s failed: %r",
            conversation_id,
            exc,
        )
        return []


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
