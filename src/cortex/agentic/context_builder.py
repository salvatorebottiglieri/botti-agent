"""Context Builder - assembles bounded reasoning context and its manifest."""

from __future__ import annotations

import inspect
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

from cortex.agentic.debug import DebugSink, RunContext
from cortex.agentic.models import (
    Context,
    ContextBlock,
    ContextManifest,
    GoalContext,
    Mode,
)
from cortex.memory.models import FactType
from cortex.sessions.models import Message, MessageRole
from cortex.tools import ConstraintContext

if TYPE_CHECKING:
    from cortex.memory.context_provider import ContextProvider
    from cortex.sessions.interfaces import SessionRepository, ThreadRepository
    from cortex.sessions.models import Thread
    from cortex.tools import ConstraintGuard, ToolRegistry
    from cortex.tools.interfaces import ToolDefinition

logger = logging.getLogger(__name__)

#: Bounds of the cross-thread context blocks (spec D7 / architecture notes).
MAX_SIBLING_SUMMARIES = 5
MAX_SUMMARY_CHARS = 2000
MAX_MAIN_CONTINUITY_MESSAGES = 10

#: How many persisted messages are read to update a thread summary, and how many
#: unsummarized messages one watermark update consumes.
SUMMARY_FETCH_LIMIT = 50
SUMMARY_BATCH_LIMIT = 20


class ContextBuilder:
    """
    Assembles context from all sources for LLM reasoning.

    Before each reasoning step, collects:
    1. Conversation history (last N messages)
    2. Relevant facts from Memory
    3. Available tool schemas
    4. Personality context
    5. Goal context (if mode=GOAL)
    6. Ambient context (time, location)

    For a sessionless run (``run_context`` supplied) it additionally composes
    the bounded cross-thread blocks: target thread window, target thread
    summary, bounded sibling summaries, the main-thread continuity window,
    the existing Memory bundle, filter tools and goal context, plus a manifest
    naming every block and truncation. Legacy single-thread builds are unchanged.
    """

    def __init__(
        self,
        session_repository: SessionRepository,
        context_provider: ContextProvider,
        tool_registry: ToolRegistry,
        constraint_guard: ConstraintGuard,
        max_messages: int = 20,
        max_facts: int = 10,
        thread_repository: ThreadRepository | None = None,
        summarizer: Any | None = None,
        max_sibling_summaries: int = MAX_SIBLING_SUMMARIES,
        max_summary_chars: int = MAX_SUMMARY_CHARS,
        max_main_continuity: int = MAX_MAIN_CONTINUITY_MESSAGES,
    ):
        self._session_repository = session_repository
        self._context_provider = context_provider
        self._tool_registry = tool_registry
        self._constraint_guard = constraint_guard
        self.max_messages = max_messages
        self.max_facts = max_facts
        self._thread_repository = thread_repository
        self._summarizer = summarizer
        self.max_sibling_summaries = max_sibling_summaries
        self.max_summary_chars = max_summary_chars
        self.max_main_continuity = max_main_continuity

    async def build(
        self,
        session_id: UUID,
        user_message: str,
        mode: Mode,
        *,
        goal_id: UUID | None = None,
        fact_types: list[str] | None = None,
        run_context: RunContext | None = None,
        debug_sink: DebugSink | None = None,
    ) -> Context:
        """Build complete reasoning context.

        Args:
            session_id: Current session/thread id
            user_message: The new message from user
            mode: CHAT or GOAL mode
            goal_id: Goal ID (for GOAL mode)
            fact_types: Filter facts by these types
            run_context: Sessionless run identifiers (enables bounded blocks)
            debug_sink: Optional structural debug recorder

        Returns:
            Assembled Context
        """
        if run_context is not None:
            context = await self._build_sessionless(
                session_id=session_id,
                user_message=user_message,
                mode=mode,
                goal_id=goal_id,
                fact_types=fact_types,
                run_context=run_context,
                debug_sink=debug_sink,
            )
            return context

        # ── Legacy single-thread path (unchanged semantics) ───────────────
        messages = await self._session_repository.get_messages(
            session_id,
            limit=self.max_messages,
        )
        user_msg = Message(
            session_id=session_id,
            role=MessageRole.USER,
            content=user_message,
        )
        messages.append(user_msg)
        legacy_truncated = len(messages) > self.max_messages
        messages = messages[-self.max_messages:]

        raw_tools = self._get_tools()
        tools = self._constraint_guard.filter_tools(
            raw_tools, ConstraintContext(session_id=session_id)
        )

        types = [FactType(t) for t in fact_types] if fact_types else None
        memory_ctx = await self._context_provider.get_memory_context(
            session_id=session_id,
            query=user_message,
            max_facts=self.max_facts,
            fact_types=types,
        )
        if memory_ctx.degraded_dimensions:
            logger.warning(
                f"MemoryContext degraded: {memory_ctx.degraded_dimensions}"
            )

        goal = None
        if mode == Mode.GOAL and goal_id:
            goal = GoalContext(
                goal_id=goal_id,
                description="",  # Will be filled by reasoner
            )

        facts_truncated = len(memory_ctx.facts) > self.max_facts
        if facts_truncated:
            memory_ctx.facts = memory_ctx.facts[: self.max_facts]

        blocks = self._memory_blocks(memory_ctx, fact_truncated=facts_truncated)
        blocks.insert(
            0,
            self._message_block(
                "thread_window",
                f"thread:{session_id}",
                messages,
                truncated=legacy_truncated,
                drop_reason=(
                    f"max_messages={self.max_messages}" if legacy_truncated else None
                ),
            ),
        )
        blocks.append(
            self._tool_block(raw_tools, tools)
        )
        if mode == Mode.GOAL:
            blocks.append(self._goal_block(goal))
        manifest = ContextManifest(
            blocks=blocks,
            degraded_dimensions=list(memory_ctx.degraded_dimensions),
        )
        context = Context(
            session_id=session_id,
            conversation=messages,
            tools=tools,
            memory=memory_ctx,
            goal=goal,
            manifest=manifest,
        )
        return context

    async def _build_sessionless(
        self,
        *,
        session_id: UUID,
        user_message: str,
        mode: Mode,
        goal_id: UUID | None,
        fact_types: list[str] | None,
        run_context: RunContext,
        debug_sink: DebugSink | None,
    ) -> Context:
        thread_id = run_context.thread_id
        thread = await self._get_thread(thread_id)
        conversation_id = run_context.conversation_id

        # Read one bounded recent slice; it serves both the target window and
        # the watermark summary update.
        fetch_limit = max(self.max_messages, SUMMARY_FETCH_LIMIT)
        recent = await self._session_repository.get_messages(
            thread_id, limit=fetch_limit
        )

        # Update the target thread's summary from persisted messages beyond the
        # bounded watermark; any summarizer/storage failure keeps the prior one.
        summary = thread.summary if thread is not None else None
        summary_truncated = False
        if thread is not None:
            summary, summary_truncated = await self._maybe_update_summary(
                thread=thread,
                messages=recent,
                run_context=run_context,
                debug_sink=debug_sink,
            )

        # Avoid duplicating the current turn when it was already persisted
        # before the context build (the loop persists the user message first).
        history = list(recent)
        if (
            history
            and history[-1].role == MessageRole.USER
            and history[-1].content == user_message
        ):
            history = history[:-1]
        messages = [
            *history,
            Message(
                session_id=session_id,
                role=MessageRole.USER,
                content=user_message,
            ),
        ]
        window_truncated = len(messages) > self.max_messages
        messages = messages[-self.max_messages:]

        # Siblings and main-thread continuity are read from thread metadata;
        # sibling raw transcripts are never fetched.
        all_threads = await self._list_threads(conversation_id, thread_id, thread)
        siblings = [
            candidate
            for candidate in all_threads
            if candidate.id != thread_id and (candidate.summary or "").strip()
        ]
        sibling_truncated = False
        sibling_reasons: list[str] = []
        if len(siblings) > self.max_sibling_summaries:
            sibling_truncated = True
            sibling_reasons.append(
                f"max_sibling_summaries={self.max_sibling_summaries}"
            )
            siblings = siblings[: self.max_sibling_summaries]
        sibling_entries: list[str] = []
        for sibling in siblings:
            raw = (sibling.summary or "").strip()
            if len(raw) > self.max_summary_chars:
                sibling_truncated = True
                sibling_reasons.append(
                    f"summary_truncated_{self.max_summary_chars}_chars"
                )
                raw = raw[: self.max_summary_chars]
            sibling_entries.append(raw)

        summary_drop: str | None = None
        if summary is None or not summary.strip():
            summary_block = ContextBlock(
                name="thread_summary",
                source=f"thread:{thread_id}:summary",
                item_count=0,
                chars=0,
                truncated=False,
                drop_reason="no_summary",
            )
            summary_value: str | None = None
        else:
            raw_summary = summary.strip()
            if len(raw_summary) > self.max_summary_chars:
                summary_truncated = True
                summary_drop = f"summary_truncated_{self.max_summary_chars}_chars"
                raw_summary = raw_summary[: self.max_summary_chars]
            if summary_truncated and summary_drop is None:
                summary_drop = f"summary_truncated_{self.max_summary_chars}_chars"
            summary_value = raw_summary
            summary_block = ContextBlock(
                name="thread_summary",
                source=f"thread:{thread_id}:summary",
                item_count=1,
                chars=len(raw_summary),
                truncated=summary_truncated,
                drop_reason=summary_drop,
            )

        main_thread = next(
            (
                candidate
                for candidate in all_threads
                if str(candidate.kind) == "main"
            ),
            None,
        )
        target_is_main = str(thread.kind) == "main" if thread is not None else False
        main_continuity: list[Message] = []
        main_truncated = False
        main_drop: str | None = None
        main_source = f"thread:{main_thread.id}" if main_thread is not None else "thread:main"
        if target_is_main:
            main_drop = "target_is_main"
        elif main_thread is None:
            main_drop = "no_main_thread"
        else:
            try:
                main_messages = await self._session_repository.get_messages(
                    main_thread.id, limit=self.max_main_continuity + 1
                )
            except Exception as exc:
                logger.warning(
                    "Reading main continuity for thread %s failed: %r", thread_id, exc
                )
                main_messages = []
                main_drop = "main_continuity_unavailable"
            else:
                if len(main_messages) > self.max_main_continuity:
                    main_truncated = True
                    main_drop = f"max_main_continuity={self.max_main_continuity}"
                main_continuity = list(
                    main_messages[-self.max_main_continuity :]
                    if self.max_main_continuity > 0
                    else []
                )
        continuity_block = self._message_block(
            "main_continuity",
            main_source,
            main_continuity,
            truncated=main_truncated,
            drop_reason=main_drop,
        )

        raw_tools = self._get_tools()
        tools = self._constraint_guard.filter_tools(
            raw_tools, ConstraintContext(session_id=thread_id)
        )

        types = [FactType(t) for t in fact_types] if fact_types else None
        memory_ctx = await self._context_provider.get_memory_context(
            session_id=thread_id,
            query=user_message,
            max_facts=self.max_facts,
            fact_types=types,
        )
        if memory_ctx.degraded_dimensions:
            logger.warning(
                f"MemoryContext degraded: {memory_ctx.degraded_dimensions}"
            )
        facts_truncated = len(memory_ctx.facts) > self.max_facts
        if facts_truncated:
            memory_ctx.facts = memory_ctx.facts[: self.max_facts]

        goal = None
        if mode == Mode.GOAL and goal_id:
            goal = GoalContext(goal_id=goal_id, description="")

        blocks = [
            self._message_block(
                "thread_window",
                f"thread:{thread_id}",
                messages,
                truncated=window_truncated,
                drop_reason=f"max_messages={self.max_messages}" if window_truncated else None,
            ),
            summary_block,
            ContextBlock(
                name="sibling_summaries",
                source=f"conversation:{conversation_id}:summaries",
                item_count=len(sibling_entries),
                chars=sum(len(entry) for entry in sibling_entries),
                truncated=sibling_truncated,
                drop_reason=(", ".join(dict.fromkeys(sibling_reasons)) or None)
                if sibling_reasons
                else (None if sibling_entries else "no_sibling_summaries"),
            ),
            continuity_block,
            *self._memory_blocks(memory_ctx, fact_truncated=facts_truncated),
            self._tool_block(raw_tools, tools),
        ]
        if mode == Mode.GOAL:
            blocks.append(self._goal_block(goal))

        manifest = ContextManifest(
            blocks=blocks,
            degraded_dimensions=list(memory_ctx.degraded_dimensions),
        )
        system_context: list[str] = []
        if summary_value:
            system_context.append(f"Thread summary: {summary_value}")
        if sibling_entries:
            system_context.append(
                "Other thread summaries:\n"
                + "\n".join(f"- {entry}" for entry in sibling_entries)
            )
        if main_continuity:
            system_context.append(
                "Earlier in the main conversation:\n"
                + "\n".join(
                    f"{message.role}: {message.content}"
                    for message in main_continuity
                )
            )

        context = Context(
            session_id=session_id,
            conversation=messages,
            tools=tools,
            memory=memory_ctx,
            goal=goal,
            manifest=manifest,
            thread_summary=summary_value,
            sibling_summaries=sibling_entries,
            main_continuity=main_continuity,
            system_context=system_context,
        )
        self._record(
            debug_sink,
            "context_assembled",
            {
                "run_id": str(run_context.run_id),
                "conversation_id": str(run_context.conversation_id),
                "thread_id": str(thread_id),
                "blocks": manifest.to_dict()["blocks"],
                "degraded_dimensions": list(memory_ctx.degraded_dimensions),
            },
        )
        return context

    async def _get_thread(self, thread_id: UUID) -> Thread | None:
        repository = self._thread_repository
        if repository is None:
            return None
        try:
            return await repository.get_thread_by_id(thread_id)
        except Exception as exc:
            logger.warning("Reading thread %s failed: %r", thread_id, exc)
            return None

    async def _list_threads(
        self, conversation_id: UUID, thread_id: UUID, target: Thread | None
    ) -> list[Thread]:
        repository = self._thread_repository
        if repository is None:
            return [target] if target is not None else []
        try:
            list_threads = getattr(repository, "list_threads", None)
            if callable(list_threads):
                threads = list(await list_threads(conversation_id))
            else:
                threads = list(await repository.list_interactive_threads(conversation_id))
        except Exception as exc:
            logger.warning(
                "Listing threads for conversation %s failed: %r", conversation_id, exc
            )
            threads = []
        if target is not None and not any(t.id == thread_id for t in threads):
            threads.insert(0, target)
        return threads

    async def _maybe_update_summary(
        self,
        *,
        thread: Thread,
        messages: list[Message],
        run_context: RunContext,
        debug_sink: DebugSink | None,
    ) -> tuple[str | None, bool]:
        previous = thread.summary
        repository = self._thread_repository
        update = getattr(repository, "update_summary", None) if repository else None
        if not callable(update) or not messages:
            return previous, False

        new_messages = self._after_watermark(
            messages, thread.summary_through_message_id
        )
        if not new_messages:
            return previous, False
        batch = new_messages[:SUMMARY_BATCH_LIMIT]
        hidden_kind = (
            str(thread.kind)
            if str(getattr(thread, "kind", "")) in ("goal", "background")
            else None
        )
        try:
            summary, truncated = await self._summarize(
                batch, previous, hidden_kind=hidden_kind
            )
        except Exception as exc:
            logger.warning(
                "Thread summary update failed for thread %s: %r; keeping prior summary",
                thread.id,
                exc,
            )
            self._record(
                debug_sink,
                "error",
                {
                    "source": "thread_summary",
                    "run_id": str(run_context.run_id),
                    "conversation_id": str(run_context.conversation_id),
                    "thread_id": str(thread.id),
                    "error": str(exc),
                },
            )
            return previous, False

        if summary is None:
            return previous, False
        if len(summary) > self.max_summary_chars:
            truncated = True
            summary = summary[: self.max_summary_chars]
        through_id = batch[-1].id
        try:
            result = update(thread.id, summary, through_id)
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            logger.warning(
                "Storing thread summary for thread %s failed: %r; keeping prior summary",
                thread.id,
                exc,
            )
            self._record(
                debug_sink,
                "error",
                {
                    "source": "thread_summary",
                    "run_id": str(run_context.run_id),
                    "conversation_id": str(run_context.conversation_id),
                    "thread_id": str(thread.id),
                    "error": str(exc),
                },
            )
            return previous, False

        self._record(
            debug_sink,
            "thread_summary_updated",
            {
                "run_id": str(run_context.run_id),
                "conversation_id": str(run_context.conversation_id),
                "thread_id": str(thread.id),
                "summary_through_message_id": str(through_id),
                "chars": len(summary),
                "truncated": truncated,
            },
        )
        return summary, truncated

    @staticmethod
    def _after_watermark(
        messages: list[Message], watermark_id: UUID | None
    ) -> list[Message]:
        if watermark_id is None:
            return list(messages)
        for index, message in enumerate(messages):
            if message.id == watermark_id:
                return list(messages[index + 1 :])
        return list(messages)

    async def _summarize(
        self,
        messages: list[Message],
        previous: str | None,
        *,
        hidden_kind: str | None = None,
    ) -> tuple[str, bool]:
        if self._summarizer is not None:
            function = getattr(self._summarizer, "summarize", None)
            if function is None and callable(self._summarizer):
                function = self._summarizer
            if function is not None:
                try:
                    result = function(messages, previous_summary=previous)
                except TypeError:
                    result = function(messages)
                if inspect.isawaitable(result):
                    result = await result
                if result is not None:
                    text = str(result).strip()
                    if text:
                        return text, len(text) > self.max_summary_chars
        return self._deterministic_summary(
            previous, messages, hidden_kind=hidden_kind
        )

    def _deterministic_summary(
        self,
        previous: str | None,
        messages: list[Message],
        *,
        hidden_kind: str | None = None,
    ) -> tuple[str, bool]:
        if hidden_kind:
            # I8: a hidden goal/background raw transcript never enters another
            # thread's prompt. The deterministic fallback synthesizes a safe
            # bounded summary (counts only), never copying raw message text.
            counts: dict[str, int] = {}
            for message in messages:
                role = str(message.role)
                counts[role] = counts.get(role, 0) + 1
            stats = ", ".join(
                f"{role}={count}" for role, count in sorted(counts.items())
            )
            summary = (
                f"Hidden {hidden_kind} thread: {len(messages)} message(s)"
                + (f" ({stats})" if stats else "")
            )
            truncated = len(summary) > self.max_summary_chars
            if truncated:
                summary = summary[: self.max_summary_chars]
            return summary, truncated
        parts: list[str] = []
        if previous and previous.strip():
            parts.append(previous.strip())
        for message in messages:
            text = " ".join(message.content.split())
            if text:
                parts.append(f"{message.role}: {text}")
        summary = " | ".join(parts)
        truncated = len(summary) > self.max_summary_chars
        if truncated:
            keep = max(self.max_summary_chars - 3, 0)
            summary = "..." + summary[-keep:] if keep else ""
            if len(summary) > self.max_summary_chars:
                summary = summary[-self.max_summary_chars :]
        return summary, truncated

    def _message_block(
        self,
        name: str,
        source: str,
        messages: list[Message],
        *,
        truncated: bool,
        drop_reason: str | None,
    ) -> ContextBlock:
        return ContextBlock(
            name=name,
            source=source,
            item_count=len(messages),
            chars=sum(len(message.content) for message in messages),
            truncated=truncated,
            drop_reason=drop_reason,
        )

    def _memory_blocks(
        self, memory: Any, *, fact_truncated: bool
    ) -> list[ContextBlock]:
        facts_block = ContextBlock(
            name="memory_facts",
            source="memory:facts",
            item_count=len(memory.facts),
            chars=sum(
                len(fact.natural_lang_repr or fact.symbolic_repr or "")
                for fact in memory.facts
            ),
            truncated=fact_truncated,
            drop_reason=f"max_facts={self.max_facts}" if fact_truncated else None,
        )
        personality_chars = 0
        if memory.personality is not None:
            personality_chars += len(str(vars(memory.personality)))
        ambient_chars = 0
        if memory.ambient is not None:
            ambient_chars += len(str(vars(memory.ambient)))
        personality_ambient = ContextBlock(
            name="memory_personality_ambient",
            source="memory:personality_ambient",
            item_count=int(memory.personality is not None)
            + int(memory.ambient is not None),
            chars=personality_chars + ambient_chars,
            truncated=False,
            drop_reason=None,
        )
        rules_block = ContextBlock(
            name="rules",
            source="memory:rules",
            item_count=len(memory.rules),
            chars=sum(
                len(getattr(rule, "condition", "")) + len(getattr(rule, "action", ""))
                for rule in memory.rules
            ),
            truncated=False,
            drop_reason=None,
        )
        inferred_block = ContextBlock(
            name="inferred_context",
            source="memory:inferred_context",
            item_count=1 if memory.context is not None else 0,
            chars=len(str(memory.context.to_payload()))
            if memory.context is not None
            else 0,
            truncated=False,
            drop_reason=None,
        )
        return [facts_block, personality_ambient, rules_block, inferred_block]

    def _tool_block(
        self, raw_tools: list[ToolDefinition], tools: list[ToolDefinition]
    ) -> ContextBlock:
        dropped = len(raw_tools) - len(tools)
        return ContextBlock(
            name="tools",
            source="tools:constraint_guard",
            item_count=len(tools),
            chars=sum(
                len(tool.name) + len(tool.description) for tool in tools
            ),
            truncated=dropped > 0,
            drop_reason="precondition_filtered" if dropped > 0 else None,
        )

    def _goal_block(self, goal: GoalContext | None) -> ContextBlock:
        return ContextBlock(
            name="goal_context",
            source="goal",
            item_count=1 if goal is not None else 0,
            chars=len(goal.description) if goal is not None else 0,
            truncated=False,
            drop_reason=None if goal is not None else "no_goal_id",
        )

    @staticmethod
    def _record(
        debug_sink: DebugSink | None, kind: str, payload: dict[str, Any]
    ) -> None:
        if debug_sink is None:
            return
        try:
            debug_sink.record(kind, payload)
        except Exception as exc:
            logger.warning(
                "Context debug record %s failed; continuing context build: %r",
                kind,
                exc,
            )

    def _get_tools(self) -> list[ToolDefinition]:
        """Get available tool schemas."""
        try:
            return self._tool_registry.get_schemas()
        except Exception as e:
            logger.warning(f"Failed to get tool schemas: {e}")
            return []

    def _satisfiable_tools(self, session_id: UUID) -> list[ToolDefinition]:
        """Get tool schemas whose preconditions hold for this session."""
        return self._constraint_guard.filter_tools(
            self._get_tools(),
            ConstraintContext(session_id=session_id),
        )

    async def build_quick(
        self,
        session_id: UUID,
        messages: list[Any],
        user_message: str,
    ) -> Context:
        """
        Build context with pre-fetched data.

        Use when you already have the data (faster than build).
        """
        # Add user message
        messages.append(Message(
            session_id=session_id,
            role=MessageRole.USER,
            content=user_message,
        ))

        # Get tools, keeping only those whose preconditions hold now
        tools = self._satisfiable_tools(session_id)

        return Context(
            session_id=session_id,
            conversation=messages,
            tools=tools,
        )
