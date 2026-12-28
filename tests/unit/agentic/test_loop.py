"""Tests for AgentLoop."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from cortex.agentic.loop import AgentLoop
from cortex.agentic.models import (
    ChatResponse,
    Context,
    Decision,
    MaxIterationsError,
)
from cortex.agentic.notices import PromotionNotices
from cortex.events.base import BaseEvent
from cortex.events.types import EventTypes
from cortex.sessions.models import Message, MessageRole
from cortex.shared.loop_events import (
    AskUserEvent,
    ErrorEvent,
    LoopEvent,
    ResponseDoneEvent,
    TextDeltaEvent,
    ThinkingEvent,
    ToolResultEvent,
    ToolStartEvent,
)
from cortex.tools.interfaces import ToolCall, ToolResult


class TestAgentLoop:
    """Tests for AgentLoop."""

    @pytest.fixture
    def mock_context_builder(self):
        """Create a mock context builder."""
        builder = MagicMock()
        builder.build = AsyncMock()
        return builder

    @pytest.fixture
    def mock_reasoner(self):
        """Create a mock reasoner."""
        reasoner = MagicMock()
        reasoner.reason = AsyncMock()
        return reasoner

    @pytest.fixture
    def mock_executor(self):
        """Create a mock executor."""
        executor = MagicMock()
        executor.execute_single = AsyncMock()
        return executor

    @pytest.fixture
    def mock_event_bus(self):
        """Create a mock event bus."""
        bus = MagicMock()
        bus.publish = AsyncMock()
        return bus

    @pytest.fixture
    def loop(self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus):
        """Create an AgentLoop."""
        return AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
        )

    @pytest.mark.asyncio
    async def test_run_chat_returns_response(self, loop, mock_context_builder, mock_reasoner):
        """Run chat should return a ChatResponse."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond("Hello!"))

        response = await loop.run_chat(session_id, "Hi")

        assert isinstance(response, ChatResponse)
        assert response.message == "Hello!"
        assert response.iterations == 0

    @pytest.mark.asyncio
    async def test_run_chat_calls_reasoner(self, loop, mock_reasoner):
        """Run chat should call the reasoner."""
        session_id = uuid4()

        mock_reasoner.reason = AsyncMock(return_value=Decision.respond("Done"))

        await loop.run_chat(session_id, "Hello")

        mock_reasoner.reason.assert_called()

    @pytest.mark.asyncio
    async def test_run_chat_with_tool_execution(self, loop, mock_context_builder, mock_reasoner, mock_executor):
        """Run chat should execute tools when reasoner decides to."""
        session_id = uuid4()

        from cortex.tools.interfaces import ToolCall, ToolResult

        tool_call = ToolCall(id="1", name="file_read", arguments={"path": "/test"})

        # First reason returns tool call, second returns response
        mock_reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools([tool_call]),
            Decision.respond("File contents are..."),
        ])

        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="1", tool_name="file_read", success=True, output="content",
        ))

        response = await loop.run_chat(session_id, "Read the file")

        assert mock_executor.execute_single.called
        assert response.iterations >= 1

    @pytest.mark.asyncio
    async def test_run_chat_max_iterations(self, loop, mock_context_builder, mock_reasoner, mock_executor):
        """Run chat should raise after max iterations."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools([
            ToolCall(id="1", name="shell", arguments={"cmd": "true"})
        ]))
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="1", tool_name="shell", success=True, output="ok",
        ))

        with pytest.raises(MaxIterationsError):
            await loop.run_chat(session_id, "Loop test", max_iterations=5)

    @pytest.mark.asyncio
    async def test_run_chat_empty_message(self, loop):
        """Run chat handles empty message."""
        session_id = uuid4()

        # Should still work
        loop._context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        loop._reasoner.reason = AsyncMock(return_value=Decision.respond("What?"))

        response = await loop.run_chat(session_id, "")

        assert response is not None

    @pytest.mark.asyncio
    async def test_run_chat_returns_complete_response(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """RESPOND path returns a complete ChatResponse with all fields."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond("Hello!"))

        response = await loop.run_chat(session_id, "Hi")

        assert isinstance(response, ChatResponse)
        assert response.message == "Hello!"
        assert response.iterations == 0
        assert response.tools_used == []
        assert response.session_id == session_id

    @pytest.mark.asyncio
    async def test_run_chat_propagates_tools_used(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """Tool round-trip propagates tools_used and iterations into the response."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()
        call = ToolCall(id="call_1", name="search", arguments={"q": "x"})

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools([call], reasoning="searching"),
            Decision.respond("Found it.", reasoning="synthesized"),
        ])
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="search", success=True, output="found",
        ))

        response = await loop.run_chat(session_id, "Find it")

        assert response.message == "Found it."
        assert response.tools_used == ["search"]
        assert response.iterations >= 1
        assert response.session_id == session_id

    @pytest.mark.asyncio
    async def test_run_chat_reraises_original_exception(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """A failing reasoner propagates the original exception, unwrapped."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(side_effect=ValueError("boom"))

        with pytest.raises(ValueError, match="boom"):
            await loop.run_chat(session_id, "Hi")

    @pytest.mark.asyncio
    async def test_run_chat_max_iterations_override_bound(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """max_iterations override bounds the loop at the override, not the default."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"cmd": "true"})

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [call], reasoning="running",
        ))
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="shell", success=True, output="ok",
        ))

        with pytest.raises(MaxIterationsError) as exc_info:
            await loop.run_chat(session_id, "Loop", max_iterations=2)

        assert exc_info.value.max_iterations == 2

    @pytest.mark.asyncio
    async def test_run_chat_empty_tool_calls_fallback(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """EXECUTE_TOOLS with empty tool_calls returns the fallback text."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [], reasoning="no tools available",
        ))

        response = await loop.run_chat(session_id, "Do something")

        assert response.message == "I couldn't determine what tools to use."
        assert response.iterations == 0
        assert response.tools_used == []
        assert response.session_id == session_id

    @pytest.mark.asyncio
    async def test_run_chat_does_not_publish_loop_events(
        self, loop, mock_context_builder, mock_reasoner, mock_event_bus
    ) -> None:
        """Loop events are caller-scoped: run_chat never publishes them on the bus."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond("Hello!"))

        response = await loop.run_chat(session_id, "Hi")

        assert response.message == "Hello!"
        mock_event_bus.publish.assert_not_called()

    @pytest.mark.asyncio
    async def test_run_chat_accumulates_multiple_deltas(self, loop, monkeypatch) -> None:
        """The drainer concatenates TextDeltaEvent deltas, not ResponseDoneEvent.message."""
        session_id = uuid4()

        async def fake_stream_chat(*args, **kwargs):
            yield TextDeltaEvent(session_id, delta="Hel")
            yield TextDeltaEvent(session_id, delta="lo")
            yield ResponseDoneEvent(
                session_id,
                message="Hello!",
                tools_used=["tool_a"],
                iterations=3,
            )

        monkeypatch.setattr(loop, "stream_chat", fake_stream_chat)

        response = await loop.run_chat(session_id, "Hi")

        assert response.message == "Hello"
        assert response.tools_used == ["tool_a"]
        assert response.iterations == 3
        assert response.session_id == session_id


class TestAgentLoopGoalMode:
    """Tests for AgentLoop goal mode."""

    @pytest.fixture
    def mock_context_builder(self):
        builder = MagicMock()
        builder.build = AsyncMock()
        return builder

    @pytest.fixture
    def mock_reasoner(self):
        reasoner = MagicMock()
        reasoner.reason = AsyncMock()
        return reasoner

    @pytest.fixture
    def mock_executor(self):
        executor = MagicMock()
        executor.execute_tools = AsyncMock()
        return executor

    @pytest.fixture
    def mock_event_bus(self):
        bus = MagicMock()
        bus.publish = AsyncMock()
        return bus

    @pytest.fixture
    def loop(self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus):
        return AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
        )

    @pytest.mark.asyncio
    async def test_run_goal_completes(self, loop, mock_context_builder, mock_reasoner):
        """Run goal should complete successfully."""
        goal_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(
            session_id=uuid4(),
            goal=MagicMock(goal_id=goal_id),
        ))
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond("Goal completed!"))

        result = await loop.run_goal(goal_id, "Clean up files")

        assert result is not None

    @pytest.mark.asyncio
    async def test_run_goal_emits_events(self, loop, mock_event_bus):
        """ExecutionModule owns terminal goal events (#258): a plain goal run
        publishes no goal.started / goal.completed / goal.failed from the loop."""
        goal_id = uuid4()

        loop._context_builder.build = AsyncMock(return_value=Context(session_id=uuid4()))
        loop._reasoner.reason = AsyncMock(return_value=Decision.respond("Done"))

        await loop.run_goal(goal_id, "Task")

        published = [call.args[0].type for call in mock_event_bus.publish.call_args_list]
        assert published == [], published

    @pytest.mark.asyncio
    async def test_run_goal_persists_tool_results_when_repository_wired(
        self, mock_context_builder, mock_executor, mock_event_bus
    ):
        """With a session repository wired, run_goal creates a real session
        and persists assistant tool-calls plus tool results (linked by
        tool_call_id) so the next context build sees them."""
        goal_id = uuid4()
        session_id = uuid4()
        call_id = "call_abc123"

        repo = MagicMock()
        repo.create = AsyncMock(return_value=MagicMock(id=session_id))
        repo.update_state = AsyncMock(return_value=MagicMock(id=session_id))
        repo.add_message = AsyncMock(return_value=MagicMock())

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_executor.execute_tools = AsyncMock(return_value=[
            ToolResult(
                tool_call_id=call_id,
                tool_name="shell",
                success=True,
                output="hello from tool",
            )
        ])

        reasoner = MagicMock()
        reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools(
                tool_calls=[ToolCall(id=call_id, name="shell", arguments={"command": "echo hi"})],
                reasoning="need output",
            ),
            Decision.respond("done", reasoning="have output"),
        ])

        loop = AgentLoop(
            context_builder=mock_context_builder,
            reasoner=reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
            session_repository=repo,
        )

        result = await loop.run_goal(goal_id, "Run a command")

        assert result.success is True
        repo.create.assert_awaited_once()
        repo.update_state.assert_awaited_once()
        # assistant tool-call message
        assistant_call = repo.add_message.await_args_list[0]
        assert assistant_call.args[1] == MessageRole.ASSISTANT
        assert assistant_call.kwargs["tool_calls"] == [
            {"id": call_id, "name": "shell", "arguments": {"command": "echo hi"}}
        ]
        # tool result message, linked by id
        result_call = repo.add_message.await_args_list[1]
        assert result_call.args[1] == MessageRole.TOOL_RESULT
        assert result_call.kwargs["tool_call_id"] == call_id
        assert result_call.args[2] == "hello from tool"

    @pytest.mark.asyncio
    async def test_run_goal_without_repository_keeps_legacy_behavior(
        self, mock_context_builder, mock_executor, mock_event_bus
    ):
        """Without a repository wired, run_goal still completes and never
        touches persistence (backward-compatible path)."""
        goal_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=uuid4()))
        mock_executor.execute_tools = AsyncMock(return_value=[])

        reasoner = MagicMock()
        reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools(
                tool_calls=[ToolCall(id="call_1", name="shell", arguments={})],
                reasoning="need output",
            ),
            Decision.respond("done", reasoning="have output"),
        ])

        loop = AgentLoop(
            context_builder=mock_context_builder,
            reasoner=reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
        )

        result = await loop.run_goal(goal_id, "Run a command")

        assert result.success is True


class TestAgentLoopEdgeCases:
    """Edge case tests for AgentLoop."""

    @pytest.fixture
    def mock_context_builder(self):
        builder = MagicMock()
        builder.build = AsyncMock(side_effect=Exception("Context error"))
        return builder

    @pytest.fixture
    def mock_reasoner(self):
        return MagicMock()

    @pytest.fixture
    def mock_executor(self):
        return MagicMock()

    @pytest.fixture
    def mock_event_bus(self):
        bus = MagicMock()
        bus.publish = AsyncMock()
        return bus

    @pytest.mark.asyncio
    async def test_run_chat_handles_context_error(self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus):
        """Run chat handles context building errors."""
        loop = AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
        )

        # Should raise or return error response
        with pytest.raises(Exception):
            await loop.run_chat(uuid4(), "Hello")

    @pytest.mark.asyncio
    async def test_run_chat_handles_reasoner_error(self):
        """Run chat handles reasoner errors."""
        mock_context_builder = MagicMock()
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=uuid4()))

        mock_reasoner = MagicMock()
        mock_reasoner.reason = AsyncMock(side_effect=Exception("LLM error"))

        loop = AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=MagicMock(),
            event_bus=MagicMock(),
        )

        # Should raise
        with pytest.raises(Exception):
            await loop.run_chat(uuid4(), "Hello")

    @pytest.mark.asyncio
    async def test_run_chat_preserves_conversation(self):
        """Run chat should preserve conversation for context."""
        mock_context_builder = MagicMock()
        mock_context_builder.build = AsyncMock(return_value=Context(
            session_id=uuid4(),
            conversation=[
                Message(session_id=uuid4(), role=MessageRole.USER, content="Hello"),
                Message(session_id=uuid4(), role=MessageRole.ASSISTANT, content="Hi!"),
            ]
        ))

        mock_reasoner = MagicMock()
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond("How can I help?"))

        loop = AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=MagicMock(),
            event_bus=MagicMock(),
        )

        await loop.run_chat(uuid4(), "What's my name?")

        # Context should include conversation history
        assert mock_context_builder.build.called


class TestStreamChat:
    """Tests for AgentLoop.stream_chat async generator."""

    @pytest.fixture
    def mock_context_builder(self):
        """Create a mock context builder."""
        builder = MagicMock()
        builder.build = AsyncMock()
        return builder

    @pytest.fixture
    def mock_reasoner(self):
        """Create a mock reasoner."""
        reasoner = MagicMock()
        reasoner.reason = AsyncMock()
        return reasoner

    @pytest.fixture
    def mock_executor(self):
        """Create a mock executor."""
        executor = MagicMock()
        executor.execute_tools = AsyncMock()
        executor.execute_single = AsyncMock()
        return executor

    @pytest.fixture
    def mock_event_bus(self):
        """Create a mock event bus."""
        bus = MagicMock()
        bus.publish = AsyncMock()
        return bus

    @pytest.fixture
    def loop(self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus):
        """Create an AgentLoop."""
        return AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
        )

    @pytest.mark.asyncio
    async def test_respond_event_sequence(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """RESPOND yields thinking -> text -> done with correct payloads."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond(
            "Hello!", reasoning="decided to greet",
        ))

        events = [e async for e in loop.stream_chat(session_id, "Hi")]

        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        assert isinstance(events[0], ThinkingEvent)
        assert events[0].message == "decided to greet"
        assert isinstance(events[1], TextDeltaEvent)
        assert events[1].delta == "Hello!"
        assert isinstance(events[2], ResponseDoneEvent)
        assert events[2].message == "Hello!"
        assert events[2].iterations == 0
        assert events[2].tools_used == []
        assert all(e.session_id == session_id for e in events)

    @pytest.mark.asyncio
    async def test_tool_round_interleaves_start_result(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """ToolStartEvent precedes ToolResultEvent per call, interleaved."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()
        call_a = ToolCall(id="call_a", name="tool_a", arguments={"x": 1})
        call_b = ToolCall(id="call_b", name="tool_b", arguments={"y": 2})

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools([call_a, call_b], reasoning="need tools"),
            Decision.respond("All done.", reasoning="finished"),
        ])
        mock_executor.execute_single = AsyncMock(side_effect=[
            ToolResult(tool_call_id="call_a", tool_name="tool_a", success=True, output="out_a"),
            ToolResult(tool_call_id="call_b", tool_name="tool_b", success=True, output="out_b"),
        ])

        events = [e async for e in loop.stream_chat(session_id, "Run tools")]

        assert [e.event_type for e in events] == [
            "thinking", "tool_start", "tool_done",
            "tool_start", "tool_done",
            "thinking", "text", "done",
        ]

        # Interleave: each call's start precedes its own result
        start_a = next(
            i for i, e in enumerate(events)
            if isinstance(e, ToolStartEvent) and e.tool_call_id == "call_a"
        )
        result_a = next(
            i for i, e in enumerate(events)
            if isinstance(e, ToolResultEvent) and e.tool_call_id == "call_a"
        )
        start_b = next(
            i for i, e in enumerate(events)
            if isinstance(e, ToolStartEvent) and e.tool_call_id == "call_b"
        )
        result_b = next(
            i for i, e in enumerate(events)
            if isinstance(e, ToolResultEvent) and e.tool_call_id == "call_b"
        )
        assert start_a < result_a < start_b < result_b

        # Tool result payloads match their calls
        result_a_event = events[result_a]
        assert isinstance(result_a_event, ToolResultEvent)
        assert result_a_event.tool_name == "tool_a"
        assert result_a_event.success is True
        assert result_a_event.output == "out_a"

        # One thinking per iteration
        assert sum(isinstance(e, ThinkingEvent) for e in events) == 2

        # Final done carries iterations and tools used
        done = events[-1]
        assert isinstance(done, ResponseDoneEvent)
        assert done.iterations == 1
        assert done.tools_used == ["tool_a", "tool_b"]

    @pytest.mark.asyncio
    async def test_tool_round_conversation_carries_tool_call_contract(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """The conversation injected into context carries an assistant message
        with the tool calls (internal shape) and a tool_result message with
        the matching tool_call_id — provider-agnostic, no LLM wire shape."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()
        call_a = ToolCall(id="call_a", name="tool_a", arguments={"x": 1})

        ctx = Context(session_id=session_id)
        mock_context_builder.build = AsyncMock(return_value=ctx)
        mock_reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools([call_a], reasoning="need tools"),
            Decision.respond("All done.", reasoning="finished"),
        ])
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_a", tool_name="tool_a", success=True, output="out_a",
        ))

        events = [e async for e in loop.stream_chat(session_id, "Run tools")]

        assert events[-1].event_type == "done"

        # Assistant message records the tool calls in the internal shape
        assistant_msgs = [
            m for m in ctx.conversation
            if m.role == MessageRole.ASSISTANT and m.tool_calls
        ]
        assert len(assistant_msgs) == 1
        assert assistant_msgs[0].tool_calls == [{
            "id": "call_a",
            "name": "tool_a",
            "arguments": {"x": 1},
        }]

        # Tool result message references the call it answers
        tool_msgs = [m for m in ctx.conversation if m.role == MessageRole.TOOL_RESULT]
        assert len(tool_msgs) == 1
        assert tool_msgs[0].tool_call_id == "call_a"
        assert "out_a" in tool_msgs[0].content

    @pytest.mark.asyncio
    async def test_empty_tool_calls_yields_fallback_response(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """Empty EXECUTE_TOOLS yields fallback text + done, iterations unchanged."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [], reasoning="no tools available",
        ))

        events = [e async for e in loop.stream_chat(session_id, "Do something")]

        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        assert isinstance(events[1], TextDeltaEvent)
        assert events[1].delta == "I couldn't determine what tools to use."
        assert isinstance(events[2], ResponseDoneEvent)
        assert events[2].message == "I couldn't determine what tools to use."
        assert events[2].iterations == 0
        assert events[2].tools_used == []

    @pytest.mark.asyncio
    async def test_max_iterations_yields_error_then_raises(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """Exceeding max iterations yields ErrorEvent(code=max_iterations), then raises."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"cmd": "true"})

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [call], reasoning="running",
        ))
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="shell", success=True, output="ok",
        ))

        events: list[LoopEvent] = []
        with pytest.raises(MaxIterationsError):
            async for event in loop.stream_chat(session_id, "Loop", max_iterations=2):
                events.append(event)

        error_events = [
            e for e in events if isinstance(e, ErrorEvent) and e.code == "max_iterations"
        ]
        assert error_events
        assert error_events[0].session_id == session_id
        assert isinstance(events[-1], ErrorEvent)

    @pytest.mark.asyncio
    async def test_exception_yields_error_then_reraises(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """A generic exception yields ErrorEvent(code=None), then re-raises."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(side_effect=ValueError("boom"))

        events: list[LoopEvent] = []
        with pytest.raises(ValueError, match="boom"):
            async for event in loop.stream_chat(session_id, "Hi"):
                events.append(event)

        assert any(
            isinstance(e, ErrorEvent) and e.code is None and e.error == "boom"
            for e in events
        )

    @pytest.mark.asyncio
    async def test_tool_failure_yields_result_not_error(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """A failed tool yields ToolResultEvent(success=False); loop continues."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"cmd": "false"})

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools([call], reasoning="running"),
            Decision.respond("Recovered.", reasoning="continued"),
        ])
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="shell", success=False, error="nope",
        ))

        events = [e async for e in loop.stream_chat(session_id, "Try it")]

        assert not any(isinstance(e, ErrorEvent) for e in events)
        result_event = next(e for e in events if isinstance(e, ToolResultEvent))
        assert result_event.success is False
        assert result_event.error == "nope"
        # The loop continued: a second thinking step followed the failure
        assert sum(isinstance(e, ThinkingEvent) for e in events) == 2
        assert isinstance(events[-1], ResponseDoneEvent)
        assert events[-1].message == "Recovered."

    @pytest.mark.asyncio
    async def test_stream_parity_with_run_chat(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """stream_chat and run_chat agree on message, iterations, tools_used."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()
        call_a = ToolCall(id="call_a", name="search", arguments={"q": "x"})
        call_b = ToolCall(id="call_b", name="read", arguments={"path": "/y"})
        results = [
            ToolResult(tool_call_id="call_a", tool_name="search", success=True, output="found"),
            ToolResult(tool_call_id="call_b", tool_name="read", success=True, output="content"),
        ]
        script = [
            Decision.execute_tools([call_a, call_b], reasoning="search then read"),
            Decision.respond("Here is the answer.", reasoning="synthesized"),
        ]

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))

        # Drain stream_chat
        mock_reasoner.reason = AsyncMock(side_effect=list(script))
        mock_executor.execute_single = AsyncMock(side_effect=list(results))
        stream_events = [e async for e in loop.stream_chat(session_id, "Find it")]
        done_event = next(e for e in stream_events if isinstance(e, ResponseDoneEvent))

        # run_chat with the same script (execute_single is exhausted by the stream half)
        mock_reasoner.reason = AsyncMock(side_effect=list(script))
        mock_executor.execute_single = AsyncMock(side_effect=list(results))
        response = await loop.run_chat(session_id, "Find it")

        assert done_event.message == response.message
        assert done_event.iterations == response.iterations
        assert done_event.tools_used == response.tools_used
        assert done_event.message == "Here is the answer."
        assert done_event.iterations == 1
        assert done_event.tools_used == ["search", "read"]

    # -- stream=True: token-by-token response via reason_stream ---------------

    @staticmethod
    def _reason_stream(*items):
        """Build an async generator over `items` (str deltas + terminal Decision),
        mimicking Reasoner.reason_stream(context)."""
        async def gen(_context):
            for it in items:
                yield it
        return gen

    @pytest.mark.asyncio
    async def test_stream_respond_emits_one_delta_per_token(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """stream=True yields a TextDeltaEvent per delta (no duplicate full-text
        delta); done carries the joined text. Thinking lands after the deltas."""
        session_id = uuid4()
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason_stream = self._reason_stream(
            "Hello", " ", "world",
            Decision.respond("Hello world", reasoning="direct"),
        )

        events = [e async for e in loop.stream_chat(session_id, "Hi", stream=True)]

        assert [e.event_type for e in events] == [
            "text", "text", "text", "thinking", "done",
        ]
        deltas = [e.delta for e in events if isinstance(e, TextDeltaEvent)]
        assert deltas == ["Hello", " ", "world"]  # exactly the streamed pieces
        done = events[-1]
        assert isinstance(done, ResponseDoneEvent)
        assert done.message == "Hello world"  # accumulated, not duplicated

    @pytest.mark.asyncio
    async def test_stream_respond_no_deltas_falls_back_to_decision_text(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """A RESPOND stream with no content deltas emits the decision text once,
        keeping the non-stream ordering (thinking -> text -> done)."""
        session_id = uuid4()
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason_stream = self._reason_stream(
            Decision.respond("Fallback text", reasoning="direct"),
        )

        events = [e async for e in loop.stream_chat(session_id, "Hi", stream=True)]

        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        deltas = [e.delta for e in events if isinstance(e, TextDeltaEvent)]
        assert deltas == ["Fallback text"]
        assert events[-1].message == "Fallback text"

    @pytest.mark.asyncio
    async def test_stream_tool_turn_carries_no_premature_text(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """A tool-call turn streams no text; the shared EXECUTE_TOOLS path runs,
        then the follow-up turn streams the response deltas."""
        from unittest.mock import MagicMock as _MagicMock

        session_id = uuid4()
        call_a = ToolCall(id="call_a", name="tool_a", arguments={"x": 1})

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        # First call: only a tool Decision (no deltas). Second: text deltas + respond.
        mock_reasoner.reason_stream = _MagicMock(side_effect=[
            self._reason_stream(
                Decision.execute_tools([call_a], reasoning="need tools"),
            )(None),
            self._reason_stream(
                "All ", "done.",
                Decision.respond("All done.", reasoning="finished"),
            )(None),
        ])
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_a", tool_name="tool_a", success=True, output="out_a",
        ))

        events = [e async for e in loop.stream_chat(session_id, "Run tools", stream=True)]

        assert [e.event_type for e in events] == [
            "thinking", "tool_start", "tool_done",
            "text", "text", "thinking", "done",
        ]
        done = events[-1]
        assert isinstance(done, ResponseDoneEvent)
        assert done.message == "All done."
        assert done.iterations == 1
        assert done.tools_used == ["tool_a"]

    @pytest.mark.asyncio
    async def test_stream_matches_run_chat_message(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """Draining the stream deltas reconstructs the same text run_chat would
        return for the equivalent non-stream decision."""
        session_id = uuid4()
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))

        mock_reasoner.reason_stream = self._reason_stream(
            "The ", "answer ", "is ", "42.",
            Decision.respond("The answer is 42.", reasoning="direct"),
        )
        stream_events = [
            e async for e in loop.stream_chat(session_id, "Q", stream=True)
        ]
        joined = "".join(
            e.delta for e in stream_events if isinstance(e, TextDeltaEvent)
        )

        mock_reasoner.reason = AsyncMock(return_value=Decision.respond(
            "The answer is 42.", reasoning="direct",
        ))
        response = await loop.run_chat(session_id, "Q")

        assert joined == response.message == "The answer is 42."

    # -- ask_user tool (B2): clarifying question halts the turn ---------------

    @pytest.mark.asyncio
    async def test_ask_user_halts_and_emits_ask_user_event(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """An ask_user tool call yields thinking -> ask_user -> done, carrying
        the question and options; no tool_start/tool_done, and ask_user is not
        counted among tools_used."""
        session_id = uuid4()
        ask_call = ToolCall(
            id="call_1", name="ask_user",
            arguments={"question": "Which file?", "options": ["a.txt", "b.txt"]},
        )
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [ask_call], reasoning="need info",
        ))
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="ask_user", success=True,
            output="Which file?", control="ask_user",
            metadata={"options": ["a.txt", "b.txt"]},
        ))

        events = [e async for e in loop.stream_chat(session_id, "Open the file")]

        assert [e.event_type for e in events] == ["thinking", "ask_user", "done"]
        ask = events[1]
        assert isinstance(ask, AskUserEvent)
        assert ask.question == "Which file?"
        assert ask.options == ["a.txt", "b.txt"]
        done = events[-1]
        assert isinstance(done, ResponseDoneEvent)
        assert done.message == "Which file?"
        assert done.tools_used == []  # ask_user is a control signal, not a tool

    @pytest.mark.asyncio
    async def test_ask_user_malformed_falls_back_to_error_text(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """A failed ask_user (no control signal) surfaces the tool error as the
        turn's response and halts — without re-executing the call."""
        session_id = uuid4()
        ask_call = ToolCall(id="call_1", name="ask_user", arguments={"question": "  "})
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [ask_call], reasoning="need info",
        ))
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="ask_user", success=False,
            error="`question` is required and must be a non-empty string.",
            control=None,
        ))

        events = [e async for e in loop.stream_chat(session_id, "Open the file")]

        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        assert "question" in events[1].delta
        # Executed exactly once (no fall-through re-execution).
        assert mock_executor.execute_single.await_count == 1

    @pytest.mark.asyncio
    async def test_run_chat_returns_ask_user_question(
        self, loop, mock_context_builder, mock_reasoner, mock_executor
    ) -> None:
        """The drain (run_chat) picks up the ask_user question as the message,
        even though it arrives as an AskUserEvent, not a TextDeltaEvent."""
        session_id = uuid4()
        ask_call = ToolCall(
            id="call_1", name="ask_user", arguments={"question": "A or B?"},
        )
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [ask_call], reasoning="need info",
        ))
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="ask_user", success=True,
            output="A or B?", control="ask_user", metadata={"options": []},
        ))

        response = await loop.run_chat(session_id, "Pick")

        assert response.message == "A or B?"


class TestStreamChatPersistence:
    """Tests for AgentLoop.stream_chat message persistence."""

    @pytest.fixture
    def mock_context_builder(self):
        """Create a mock context builder."""
        builder = MagicMock()
        builder.max_messages = 20
        builder.build = AsyncMock()
        return builder

    @pytest.fixture
    def mock_reasoner(self):
        """Create a mock reasoner."""
        reasoner = MagicMock()
        reasoner.reason = AsyncMock()
        return reasoner

    @pytest.fixture
    def mock_executor(self):
        """Create a mock executor."""
        executor = MagicMock()
        executor.execute_single = AsyncMock()
        return executor

    @pytest.fixture
    def mock_event_bus(self):
        """Create a mock event bus."""
        bus = MagicMock()
        bus.publish = AsyncMock()
        return bus

    @pytest.fixture
    def repo(self):
        """Create a mocked session repository."""
        repository = MagicMock()
        repository.add_message = AsyncMock(return_value=MagicMock())
        repository.get_messages = AsyncMock(return_value=[])
        return repository

    @pytest.fixture
    def loop(self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus):
        """Create an AgentLoop without a session repository."""
        return AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
        )

    def make_loop(
        self,
        mock_context_builder,
        mock_reasoner,
        mock_executor,
        mock_event_bus,
        repo,
    ) -> AgentLoop:
        """Create an AgentLoop with a wired session repository."""
        return AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
            session_repository=repo,
        )

    @pytest.mark.asyncio
    async def test_respond_persists_user_then_assistant(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
    ) -> None:
        """RESPOND persists USER then ASSISTANT in order, with correct content."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond(
            "Hello!", reasoning="decided to greet",
        ))

        loop = self.make_loop(
            mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
        )

        events = [e async for e in loop.stream_chat(session_id, "Hi")]

        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        calls = repo.add_message.await_args_list
        assert [c.args[1] for c in calls] == [MessageRole.USER, MessageRole.ASSISTANT]
        assert calls[0].args[0] == session_id
        assert calls[0].args[2] == "Hi"
        assert calls[1].args[0] == session_id
        assert calls[1].args[2] == "Hello!"

    @pytest.mark.asyncio
    async def test_tool_round_trip_persists_full_sequence(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
    ) -> None:
        """Tool round-trip persists USER, ASSISTANT(tool_calls), TOOL_RESULT,
        ASSISTANT(text) in order, with the internal tool-call shape."""
        from cortex.tools.interfaces import ToolResult

        session_id = uuid4()
        call = ToolCall(id="call_1", name="search", arguments={"q": "x"})

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools([call], reasoning="searching"),
            Decision.respond("Found it.", reasoning="synthesized"),
        ])
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="search", success=True, output="found",
        ))

        loop = self.make_loop(
            mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
        )

        events = [e async for e in loop.stream_chat(session_id, "Find it")]

        assert isinstance(events[-1], ResponseDoneEvent)
        calls = repo.add_message.await_args_list
        assert [c.args[1] for c in calls] == [
            MessageRole.USER,
            MessageRole.ASSISTANT,
            MessageRole.TOOL_RESULT,
            MessageRole.ASSISTANT,
        ]
        # user message
        assert calls[0].args[2] == "Find it"
        # assistant tool-call message, internal shape
        assert calls[1].args[2] == ""
        assert calls[1].kwargs["tool_calls"] == [
            {"id": "call_1", "name": "search", "arguments": {"q": "x"}}
        ]
        # tool result, linked by id
        assert calls[2].args[2] == "found"
        assert calls[2].kwargs["tool_call_id"] == "call_1"
        # final assistant text
        assert calls[3].args[2] == "Found it."

    @pytest.mark.asyncio
    async def test_seeds_history_from_repository(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
    ) -> None:
        """Prior messages are seeded into the conversation before the new
        user message; get_messages is called with limit == max_messages - 1."""
        session_id = uuid4()
        prior = [
            Message(session_id=session_id, role=MessageRole.USER, content="first"),
            Message(session_id=session_id, role=MessageRole.ASSISTANT, content="first reply"),
        ]
        repo.get_messages = AsyncMock(return_value=list(prior))

        mock_context_builder.max_messages = 20
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        seen: dict[str, list[Message]] = {}

        async def record_reason(context):
            seen["conversation"] = list(context.conversation)
            return Decision.respond("How can I help?", reasoning="greeting")

        mock_reasoner.reason = AsyncMock(side_effect=record_reason)

        loop = self.make_loop(
            mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
        )

        events = [e async for e in loop.stream_chat(session_id, "second")]

        assert isinstance(events[-1], ResponseDoneEvent)
        repo.get_messages.assert_awaited_once_with(session_id, limit=19)
        conv = seen["conversation"]
        assert [m.content for m in conv[:2]] == ["first", "first reply"]
        assert conv[-1].role == MessageRole.USER
        assert conv[-1].content == "second"
        assert len(conv) == 3

    @pytest.mark.asyncio
    async def test_without_repository_skips_persistence(
        self, loop, mock_context_builder, mock_reasoner
    ) -> None:
        """Without a repository wired, stream_chat still streams normally and
        never persists anything (backward-compatible path)."""
        session_id = uuid4()

        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond(
            "Hello!", reasoning="decided to greet",
        ))

        events = [e async for e in loop.stream_chat(session_id, "Hi")]

        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        assert loop._session_repository is None

    @pytest.mark.asyncio
    async def test_ask_user_persists_question_as_assistant_no_tool_call(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
    ) -> None:
        """B2: the ask_user question is persisted as a plain ASSISTANT message —
        USER then ASSISTANT — with NO tool_call/tool_result stored, so providers
        never see a dangling tool call."""
        session_id = uuid4()
        ask_call = ToolCall(
            id="call_1", name="ask_user", arguments={"question": "A or B?"},
        )
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [ask_call], reasoning="need info",
        ))
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="ask_user", success=True,
            output="A or B?", control="ask_user", metadata={"options": []},
        ))

        loop = self.make_loop(
            mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
        )

        _ = [e async for e in loop.stream_chat(session_id, "Pick")]

        calls = repo.add_message.await_args_list
        # Exactly USER then ASSISTANT — no TOOL_RESULT round.
        assert [c.args[1] for c in calls] == [MessageRole.USER, MessageRole.ASSISTANT]
        assert calls[1].args[2] == "A or B?"
        # No persisted message carries tool_calls (no dangling assistant call).
        assert all(c.kwargs.get("tool_calls") is None for c in calls)


class TestPromotionNotices:
    """#173: a pending promotion line opens the next chat turn.

    The line is fixed copy, so it must not reach the session history the model
    reads next turn — the user sees it and `run_chat` returns it, nothing else.
    """

    LINE = "Rule confirmed: book a table → confirm first"

    @pytest.fixture
    def mock_context_builder(self):
        builder = MagicMock()
        builder.max_messages = 20
        builder.build = AsyncMock()
        return builder

    @pytest.fixture
    def mock_reasoner(self):
        reasoner = MagicMock()
        reasoner.reason = AsyncMock()
        return reasoner

    @pytest.fixture
    def mock_executor(self):
        executor = MagicMock()
        executor.execute_single = AsyncMock()
        return executor

    @pytest.fixture
    def mock_event_bus(self):
        bus = MagicMock()
        bus.publish = AsyncMock()
        return bus

    @pytest.fixture
    def repo(self):
        repository = MagicMock()
        repository.add_message = AsyncMock(return_value=MagicMock())
        repository.get_messages = AsyncMock(return_value=[])
        return repository

    def make_loop(
        self,
        mock_context_builder,
        mock_reasoner,
        mock_executor,
        mock_event_bus,
        notices=None,
        repo=None,
    ) -> AgentLoop:
        return AgentLoop(
            context_builder=mock_context_builder,
            reasoner=mock_reasoner,
            executor=mock_executor,
            event_bus=mock_event_bus,
            session_repository=repo,
            notices=notices,
            now=lambda: 0.0,
        )

    async def _notices_with(self, *lines: str):
        notices = PromotionNotices()
        for line in lines:
            await notices.handle(
                BaseEvent.create(
                    event_type=EventTypes.RULE_PROMOTED,
                    payload={"line": line},
                    source_module="rules",
                )
            )
        return notices

    async def _greeting(self, mock_context_builder, mock_reasoner, session_id) -> None:
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.respond("Hello!"))

    @pytest.mark.asyncio
    async def test_a_pending_line_opens_the_turn_and_the_done_message_carries_it(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus
    ) -> None:
        """Witness: a line prepended after the answer (or only in the done
        message) is not "the first text delta" the client reads."""
        session_id = uuid4()
        await self._greeting(mock_context_builder, mock_reasoner, session_id)
        loop = self.make_loop(
            mock_context_builder,
            mock_reasoner,
            mock_executor,
            mock_event_bus,
            notices=await self._notices_with(self.LINE),
        )

        events = [e async for e in loop.stream_chat(session_id, "Hi")]

        assert [e.event_type for e in events] == ["text", "thinking", "text", "done"]
        assert isinstance(events[0], TextDeltaEvent)
        assert events[0].delta == f"{self.LINE}\n"
        assert isinstance(events[1], ThinkingEvent)
        assert events[2].delta == "Hello!"
        done = events[3]
        assert isinstance(done, ResponseDoneEvent)
        assert done.message == f"{self.LINE}\nHello!"

    @pytest.mark.asyncio
    async def test_run_chat_returns_the_line_and_the_answer(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus
    ) -> None:
        """Witness: the drain accumulates the same delta, so its message must
        equal the done frame's — one prefix, not two code paths."""
        session_id = uuid4()
        await self._greeting(mock_context_builder, mock_reasoner, session_id)
        loop = self.make_loop(
            mock_context_builder,
            mock_reasoner,
            mock_executor,
            mock_event_bus,
            notices=await self._notices_with(self.LINE),
        )

        response = await loop.run_chat(session_id, "Hi")

        assert response.message == f"{self.LINE}\nHello!"
        assert response.notice == self.LINE

    @pytest.mark.asyncio
    async def test_the_turn_after_the_only_line_has_none(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus
    ) -> None:
        """Witness: AC 5 — the line appears once, not on every later turn."""
        session_id = uuid4()
        await self._greeting(mock_context_builder, mock_reasoner, session_id)
        notices = await self._notices_with(self.LINE)
        loop = self.make_loop(
            mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, notices=notices
        )

        first = [e async for e in loop.stream_chat(session_id, "Hi")]
        events = [e async for e in loop.stream_chat(session_id, "Hi")]

        assert [e.event_type for e in first] == ["text", "thinking", "text", "done"]
        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        assert events[-1].message == "Hello!"

    @pytest.mark.asyncio
    async def test_a_second_promotion_gets_its_own_line(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus
    ) -> None:
        """Witness: Decision 5 — one line per turn, oldest first; the second
        promotion is announced in the turn after its own."""
        session_id = uuid4()
        await self._greeting(mock_context_builder, mock_reasoner, session_id)
        loop = self.make_loop(
            mock_context_builder,
            mock_reasoner,
            mock_executor,
            mock_event_bus,
            notices=await self._notices_with(self.LINE, "Rule confirmed: d → e"),
        )

        [e async for e in loop.stream_chat(session_id, "Hi")]
        events = [e async for e in loop.stream_chat(session_id, "Hi")]

        assert [e.event_type for e in events] == ["text", "thinking", "text", "done"]
        assert events[0].delta == "Rule confirmed: d → e\n"
        assert events[-1].message == "Rule confirmed: d → e\nHello!"

    @pytest.mark.asyncio
    async def test_with_no_notices_the_stream_is_unchanged(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus
    ) -> None:
        """Witness: a loop built as before, and a loop with an empty buffer,
        emit the very same frames — no notices means the loop is what it was."""
        session_id = uuid4()
        await self._greeting(mock_context_builder, mock_reasoner, session_id)
        without = self.make_loop(
            mock_context_builder, mock_reasoner, mock_executor, mock_event_bus
        )
        empty = self.make_loop(
            mock_context_builder,
            mock_reasoner,
            mock_executor,
            mock_event_bus,
            notices=PromotionNotices(),
        )

        before = [e.to_dict() for e in [e async for e in without.stream_chat(session_id, "Hi")]]
        after = [e.to_dict() for e in [e async for e in empty.stream_chat(session_id, "Hi")]]

        assert after == before
        assert [e["event_type"] for e in after] == ["thinking", "text", "done"]
        assert after[-1]["message"] == "Hello!"

    @pytest.mark.asyncio
    async def test_a_clarifying_question_carries_the_line(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus
    ) -> None:
        """Witness: a clarifying question is a response too; `run_chat` picks
        the line up from the delta, so the done frame must agree with it."""
        session_id = uuid4()
        ask_call = ToolCall(id="call_1", name="ask_user", arguments={"question": "A or B?"})
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(return_value=Decision.execute_tools(
            [ask_call], reasoning="need info",
        ))
        mock_executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="ask_user", success=True,
            output="A or B?", control="ask_user", metadata={"options": []},
        ))
        loop = self.make_loop(
            mock_context_builder,
            mock_reasoner,
            mock_executor,
            mock_event_bus,
            notices=await self._notices_with(self.LINE),
        )

        events = [e async for e in loop.stream_chat(session_id, "Open the file")]

        assert [e.event_type for e in events] == ["text", "thinking", "ask_user", "done"]
        assert isinstance(events[2], AskUserEvent)
        assert events[2].question == "A or B?"
        assert events[3].message == f"{self.LINE}\nA or B?"

    @pytest.mark.asyncio
    async def test_the_fallback_carries_the_line(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus
    ) -> None:
        """Witness: the no-tools fallback is a terminal text too — a prefix
        applied only to the RESPOND branch leaves the two callers disagreeing."""
        session_id = uuid4()
        mock_context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        mock_reasoner.reason = AsyncMock(
            return_value=Decision.execute_tools([], reasoning="no tools available")
        )
        loop = self.make_loop(
            mock_context_builder,
            mock_reasoner,
            mock_executor,
            mock_event_bus,
            notices=await self._notices_with(self.LINE),
        )

        events = [e async for e in loop.stream_chat(session_id, "Do something")]

        assert [e.event_type for e in events] == ["text", "thinking", "text", "done"]
        assert events[-1].message == (
            f"{self.LINE}\nI couldn't determine what tools to use."
        )

    @pytest.mark.asyncio
    async def test_the_line_is_never_persisted_as_assistant_history(
        self, mock_context_builder, mock_reasoner, mock_executor, mock_event_bus, repo
    ) -> None:
        """Witness: history is what the model reads next turn; persisting the
        line teaches it to announce its own promotions."""
        session_id = uuid4()
        await self._greeting(mock_context_builder, mock_reasoner, session_id)
        loop = self.make_loop(
            mock_context_builder,
            mock_reasoner,
            mock_executor,
            mock_event_bus,
            notices=await self._notices_with(self.LINE),
            repo=repo,
        )

        events = [e async for e in loop.stream_chat(session_id, "Hi")]

        assert [e.event_type for e in events] == ["text", "thinking", "text", "done"]
        assistant = [
            call.args[2]
            for call in repo.add_message.await_args_list
            if call.args[1] is MessageRole.ASSISTANT
        ]
        assert assistant == ["Hello!"]


class TestSessionStamp:
    """#203: the loop stamps the session a remote tool call belongs to."""

    @pytest.fixture
    def executor(self):
        executor = MagicMock()
        executor.execute_single = AsyncMock()
        executor.execute_tools = AsyncMock()
        return executor

    @pytest.fixture
    def context_builder(self):
        builder = MagicMock()
        builder.build = AsyncMock()
        return builder

    @pytest.fixture
    def loop(self, context_builder, executor):
        return AgentLoop(
            context_builder=context_builder,
            reasoner=MagicMock(),
            executor=executor,
            event_bus=MagicMock(),
        )

    @pytest.mark.asyncio
    async def test_the_chat_path_stamps_the_session_on_every_call(
        self, loop, context_builder, executor
    ) -> None:
        session_id = uuid4()
        call = ToolCall(id="call_1", name="file_read", arguments={"path": "/tmp/x"})

        context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        loop._reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools([call], reasoning="read the file"),
            Decision.respond("done", reasoning="read it"),
        ])
        executor.execute_single = AsyncMock(return_value=ToolResult(
            tool_call_id="call_1", tool_name="file_read", success=True, output="x",
        ))

        await loop.run_chat(session_id, "read it")

        handed = executor.execute_single.await_args.args[0]
        assert handed.session_id == session_id

    @pytest.mark.asyncio
    async def test_the_goal_path_stamps_the_session_on_every_call(
        self, loop, context_builder, executor
    ) -> None:
        goal_id = uuid4()
        session_id = uuid4()
        calls = [
            ToolCall(id="call_1", name="file_read", arguments={"path": "/tmp/a"}),
            ToolCall(id="call_2", name="grep", arguments={"pattern": "x"}),
        ]

        repo = MagicMock()
        repo.create = AsyncMock(return_value=MagicMock(id=session_id))
        repo.update_state = AsyncMock(return_value=MagicMock(id=session_id))
        repo.add_message = AsyncMock(return_value=MagicMock())
        loop._session_repository = repo

        context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
        loop._reasoner.reason = AsyncMock(side_effect=[
            Decision.execute_tools(calls, reasoning="need both"),
            Decision.respond("done", reasoning="finished"),
        ])
        executor.execute_tools = AsyncMock(return_value=[
            ToolResult(tool_call_id="call_1", tool_name="file_read", success=True, output="a"),
            ToolResult(tool_call_id="call_2", tool_name="grep", success=True, output="b"),
        ])

        await loop.run_goal(goal_id, "read and grep")

        handed = executor.execute_tools.await_args.args[0]
        assert [call.session_id for call in handed] == [session_id, session_id]
