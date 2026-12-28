"""Tests for consent as a loop halt (issue #204).

The loop is driven through ``AgentLoop.stream_chat`` with the same fakes
``test_loop.py`` uses, plus a fake ``ConsentGate`` that records its calls and
an executor that can answer a call with ``control=CONSENT_CONTROL``.
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from cortex.agentic.loop import AgentLoop
from cortex.agentic.models import Context, Decision
from cortex.eval.runner import _drive_turn
from cortex.sessions.models import MessageRole
from cortex.shared.access import (
    CONSENT_CONTROL,
    CONSENT_OPTIONS,
    ConsentDecision,
    parse_consent_reply,
)
from cortex.shared.loop_events import (
    ConsentRequestedEvent,
    LoopEvent,
    ResponseDoneEvent,
    TextDeltaEvent,
    ThinkingEvent,
    ToolResultEvent,
    ToolStartEvent,
)
from cortex.tools import PendingConsent
from cortex.tools.interfaces import ToolCall, ToolResult

QUESTION = "Approve shell? rm -rf /tmp/x is outside the policy"


class FakeGate:
    """Records the loop's gate calls; answers with the configured result."""

    def __init__(
        self,
        pending: PendingConsent | None = None,
        result: ToolResult | None = None,
        error: Exception | None = None,
        pending_error: Exception | None = None,
    ) -> None:
        self.pending = pending
        self.result = result
        self.error = error
        self.pending_error = pending_error
        self.pending_calls: list[UUID] = []
        self.resolve_calls: list[tuple[UUID, ConsentDecision]] = []

    def pending_consent(self, session_id: UUID) -> PendingConsent | None:
        self.pending_calls.append(session_id)
        if self.pending_error is not None:
            raise self.pending_error
        return self.pending

    async def resolve_consent(
        self, session_id: UUID, decision: ConsentDecision
    ) -> ToolResult | None:
        self.resolve_calls.append((session_id, decision))
        if self.error is not None:
            raise self.error
        return self.result


def make_pending(call: ToolCall, session_id: UUID) -> PendingConsent:
    return PendingConsent(
        session_id=session_id,
        call=call,
        question=QUESTION,
        expires_at=1_000_000.0,
    )


def make_loop(
    *,
    gate: FakeGate | None = None,
    reasoner: MagicMock | None = None,
    executor: MagicMock | None = None,
    repo: MagicMock | None = None,
    event_bus: MagicMock | None = None,
) -> tuple[AgentLoop, MagicMock, MagicMock]:
    builder = MagicMock()
    builder.max_messages = 20

    async def build(session_id: UUID, user_message: str, mode: Any, **_: Any) -> Context:
        return Context(session_id=session_id)

    builder.build = AsyncMock(side_effect=build)

    if reasoner is None:
        reasoner = MagicMock()
        reasoner.reason = AsyncMock()
    if executor is None:
        executor = MagicMock()
        executor.execute_single = AsyncMock()

    loop = AgentLoop(
        context_builder=builder,
        reasoner=reasoner,
        executor=executor,
        event_bus=event_bus if event_bus is not None else MagicMock(),
        session_repository=repo,
        consent_gate=gate,
    )
    return loop, reasoner, executor


def make_repo() -> MagicMock:
    repo = MagicMock()
    repo.add_message = AsyncMock(return_value=MagicMock())
    repo.get_messages = AsyncMock(return_value=[])
    return repo


def consent_result(call: ToolCall, *, question: str = QUESTION) -> ToolResult:
    return ToolResult(
        tool_call_id=call.id,
        tool_name=call.name,
        success=False,
        error="outside the policy",
        control=CONSENT_CONTROL,
        metadata={
            "call_id": call.id,
            "tool_name": call.name,
            "question": question,
        },
    )


class TestConsentOptions:
    def test_every_option_parses_back_to_a_decision(self) -> None:
        """The options the UI shows are exactly the answers the parser knows."""
        assert [parse_consent_reply(option) for option in CONSENT_OPTIONS] == [
            ConsentDecision.APPROVE,
            ConsentDecision.APPROVE_SESSION,
            ConsentDecision.DENY,
        ]


class TestConsentHalt:
    @pytest.mark.asyncio
    async def test_consent_halts_the_turn_without_executing(self) -> None:
        """A consent_required result emits the tool events, the consent request,
        then done — and persists nothing of the round."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "rm -rf /tmp/x"})
        gate = FakeGate()
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(
            side_effect=[
                Decision.execute_tools([call], reasoning="needs the host"),
                Decision.respond("should not reach the reasoner", reasoning="halted"),
            ]
        )
        executor = MagicMock()
        executor.execute_single = AsyncMock(return_value=consent_result(call))
        repo = make_repo()
        loop, _, _ = make_loop(
            gate=gate, reasoner=reasoner, executor=executor, repo=repo
        )

        events = [e async for e in loop.stream_chat(session_id, "delete it")]

        assert [e.event_type for e in events] == [
            "thinking",
            "tool_start",
            "tool_done",
            "consent_requested",
            "done",
        ]
        request = events[3]
        assert isinstance(request, ConsentRequestedEvent)
        assert request.tool_name == "shell"
        assert request.tool_call_id == "call_1"
        assert request.question == QUESTION
        assert request.options == list(CONSENT_OPTIONS)
        done = events[-1]
        assert isinstance(done, ResponseDoneEvent)
        assert done.message == QUESTION
        # Nothing of the halted round is persisted, only the question.
        calls = repo.add_message.await_args_list
        assert [c.args[1] for c in calls] == [MessageRole.USER, MessageRole.ASSISTANT]
        assert calls[1].args[2] == QUESTION
        assert all(c.kwargs.get("tool_calls") is None for c in calls)
        assert all(c.args[1] != MessageRole.TOOL_RESULT for c in calls)
        # The reasoner never ran a second iteration.
        assert reasoner.reason.await_count == 1
        assert gate.resolve_calls == []

    @pytest.mark.asyncio
    async def test_run_chat_returns_the_consent_question(self) -> None:
        """The drain (`run_chat`) makes the consent question the turn's
        message — no text delta carries it, as with ask_user."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "rm"})
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.execute_tools([call]))
        executor = MagicMock()
        executor.execute_single = AsyncMock(return_value=consent_result(call))
        loop, _, _ = make_loop(
            gate=FakeGate(), reasoner=reasoner, executor=executor, repo=make_repo()
        )

        response = await loop.run_chat(session_id, "delete it")

        assert response.message == QUESTION

    @pytest.mark.asyncio
    async def test_the_eval_drain_keeps_the_consent_question(self) -> None:
        """The eval runner's per-turn drain must not lose a consent halt."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "rm"})
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.execute_tools([call]))
        executor = MagicMock()
        executor.execute_single = AsyncMock(return_value=consent_result(call))
        loop, _, _ = make_loop(
            gate=FakeGate(), reasoner=reasoner, executor=executor, repo=make_repo()
        )
        events: list[LoopEvent] = []

        final_text = await _drive_turn(loop, session_id, "delete it", events)

        assert any(isinstance(e, ConsentRequestedEvent) for e in events)
        assert final_text == QUESTION

    @pytest.mark.asyncio
    async def test_the_halted_call_is_not_reported_as_used(self) -> None:
        """`done` must not name a call that never ran: the halt re-issues it."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "rm"})
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.execute_tools([call]))
        executor = MagicMock()
        executor.execute_single = AsyncMock(return_value=consent_result(call))
        loop, _, _ = make_loop(
            gate=FakeGate(), reasoner=reasoner, executor=executor, repo=make_repo()
        )

        events = [e async for e in loop.stream_chat(session_id, "delete it")]

        done = events[-1]
        assert isinstance(done, ResponseDoneEvent)
        assert done.tools_used == []

    @pytest.mark.asyncio
    async def test_a_halt_persists_nothing_from_the_earlier_calls(self) -> None:
        """A round that halts on its second call stores nothing of its first
        either: the resume re-issues the whole round, never a partial one."""
        session_id = uuid4()
        first = ToolCall(id="call_1", name="file_read", arguments={"path": "/ok"})
        second = ToolCall(id="call_2", name="shell", arguments={"command": "rm"})
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.execute_tools([first, second]))
        executor = MagicMock()
        executor.execute_single = AsyncMock(
            side_effect=[
                ToolResult(
                    tool_call_id=first.id,
                    tool_name=first.name,
                    success=True,
                    output="content",
                ),
                consent_result(second),
            ]
        )
        repo = make_repo()
        loop, _, _ = make_loop(
            gate=FakeGate(), reasoner=reasoner, executor=executor, repo=repo
        )

        events = [e async for e in loop.stream_chat(session_id, "do both")]

        assert [e.event_type for e in events] == [
            "thinking",
            "tool_start",
            "tool_done",
            "tool_start",
            "tool_done",
            "consent_requested",
            "done",
        ]
        calls = repo.add_message.await_args_list
        assert [c.args[1] for c in calls] == [MessageRole.USER, MessageRole.ASSISTANT]
        assert all(c.args[1] != MessageRole.TOOL_RESULT for c in calls)
        assert all(c.kwargs.get("tool_calls") is None for c in calls)
        # The calls that did run stay reported; only the halted one is dropped.
        done = events[-1]
        assert isinstance(done, ResponseDoneEvent)
        assert done.tools_used == ["file_read"]

    @pytest.mark.asyncio
    async def test_the_consent_question_falls_back_to_the_error(self) -> None:
        """Without a metadata question, the result's error is the question."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={})
        result = ToolResult(
            tool_call_id=call.id,
            tool_name=call.name,
            success=False,
            error="outside the policy",
            control=CONSENT_CONTROL,
        )
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.execute_tools([call]))
        executor = MagicMock()
        executor.execute_single = AsyncMock(return_value=result)
        loop, _, _ = make_loop(
            gate=FakeGate(), reasoner=reasoner, executor=executor
        )

        events = [e async for e in loop.stream_chat(session_id, "delete it")]

        request = next(e for e in events if isinstance(e, ConsentRequestedEvent))
        assert request.question == "outside the policy"

    @pytest.mark.asyncio
    async def test_sidecar_down_does_not_halt_the_turn(self) -> None:
        """L5: an ordinary failed result is fed back to the model, not a halt."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="file_read", arguments={"path": "/x"})
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(
            side_effect=[
                Decision.execute_tools([call], reasoning="read it"),
                Decision.respond("The sidecar is down.", reasoning="recovered"),
            ]
        )
        executor = MagicMock()
        executor.execute_single = AsyncMock(
            return_value=ToolResult(
                tool_call_id=call.id,
                tool_name=call.name,
                success=False,
                error="access sidecar unreachable",
            )
        )
        loop, _, _ = make_loop(
            gate=FakeGate(), reasoner=reasoner, executor=executor
        )

        events = [e async for e in loop.stream_chat(session_id, "read it")]

        assert not any(isinstance(e, ConsentRequestedEvent) for e in events)
        result = next(e for e in events if isinstance(e, ToolResultEvent))
        assert result.success is False
        assert result.error == "access sidecar unreachable"
        assert isinstance(events[-1], ResponseDoneEvent)
        assert events[-1].message == "The sidecar is down."


class TestConsentRequestedEvent:
    """N-7: a consent halt publishes consent.requested once; nothing else does."""

    @pytest.mark.asyncio
    async def test_consent_halt_publishes_consent_requested_once(self) -> None:
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "rm -rf /tmp/x"})
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.execute_tools([call]))
        executor = MagicMock()
        executor.execute_single = AsyncMock(return_value=consent_result(call))
        bus = MagicMock()
        bus.publish = AsyncMock()
        loop, _, _ = make_loop(
            gate=FakeGate(),
            reasoner=reasoner,
            executor=executor,
            repo=make_repo(),
            event_bus=bus,
        )

        events = [e async for e in loop.stream_chat(session_id, "delete it")]

        published = [call.args[0] for call in bus.publish.call_args_list]
        consent = [event for event in published if event.type == "consent.requested"]
        assert len(consent) == 1, [event.type for event in published]
        assert consent[0].payload == {
            "session_id": str(session_id),
            "tool_name": "shell",
            "tool_call_id": "call_1",
            "question": QUESTION,
        }
        assert any(isinstance(event, ConsentRequestedEvent) for event in events)

    @pytest.mark.asyncio
    async def test_a_normal_turn_publishes_no_consent_requested(self) -> None:
        session_id = uuid4()
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Hello!"))
        bus = MagicMock()
        bus.publish = AsyncMock()
        loop, _, _ = make_loop(reasoner=reasoner, event_bus=bus)

        _ = [event async for event in loop.stream_chat(session_id, "hi")]

        assert [call.args[0].type for call in bus.publish.call_args_list] == []

    @pytest.mark.asyncio
    async def test_run_goal_publishes_no_terminal_goal_or_consent_event(self) -> None:
        """N-6/N-7: the loop leaves terminal goal events to ExecutionModule."""
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Done"))
        bus = MagicMock()
        bus.publish = AsyncMock()
        loop, _, _ = make_loop(reasoner=reasoner, event_bus=bus)

        await loop.run_goal(uuid4(), "Task")

        published = [call.args[0].type for call in bus.publish.call_args_list]
        assert "goal.completed" not in published
        assert "goal.failed" not in published
        assert "goal.started" not in published
        assert "consent.requested" not in published

    @pytest.mark.asyncio
    async def test_run_goal_keeps_emitting_goal_progress(self) -> None:
        call = ToolCall(id="call_1", name="file_read", arguments={"path": "/x"})
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(
            side_effect=[
                Decision.execute_tools([call]),
                Decision.respond("Done"),
            ]
        )
        executor = MagicMock()
        executor.execute_tools = AsyncMock(
            return_value=[
                ToolResult(
                    tool_call_id=call.id,
                    tool_name=call.name,
                    success=True,
                    output="ok",
                )
            ]
        )
        bus = MagicMock()
        bus.publish = AsyncMock()
        loop, _, _ = make_loop(
            reasoner=reasoner, executor=executor, event_bus=bus
        )

        await loop.run_goal(uuid4(), "Task")

        published = [call.args[0].type for call in bus.publish.call_args_list]
        assert published == ["goal.progress"], published


class TestConsentResume:
    @pytest.mark.asyncio
    async def test_approve_re_executes_the_same_call(self) -> None:
        """approve resolves the pending call, persists the assistant tool-call
        round and its result, then the loop continues and answers."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "rm -rf /tmp/x"})
        pending = make_pending(call, session_id)
        result = ToolResult(
            tool_call_id=call.id,
            tool_name=call.name,
            success=True,
            output="removed",
            execution_time_ms=3.0,
        )
        gate = FakeGate(pending=pending, result=result)
        seen: dict[str, Any] = {}

        async def reason(context: Context) -> Decision:
            seen["conversation"] = list(context.conversation)
            return Decision.respond("Done.", reasoning="resumed")

        reasoner = MagicMock()
        reasoner.reason = AsyncMock(side_effect=reason)
        executor = MagicMock()
        executor.execute_single = AsyncMock()
        repo = make_repo()
        loop, _, _ = make_loop(
            gate=gate, reasoner=reasoner, executor=executor, repo=repo
        )

        events = [e async for e in loop.stream_chat(session_id, "approve")]

        assert gate.resolve_calls == [(session_id, ConsentDecision.APPROVE)]
        assert [e.event_type for e in events] == [
            "tool_start",
            "tool_done",
            "thinking",
            "text",
            "done",
        ]
        start = events[0]
        assert isinstance(start, ToolStartEvent)
        assert start.tool_call_id == call.id
        done_event = events[1]
        assert isinstance(done_event, ToolResultEvent)
        assert done_event.success is True
        assert done_event.output == "removed"
        # The loop continued with the resumed output.
        done = events[-1]
        assert isinstance(done, ResponseDoneEvent)
        assert done.message == "Done."
        assert done.tools_used == []
        # Persisted: the user answer, then the exact call and its result.
        calls = repo.add_message.await_args_list
        assert [c.args[1] for c in calls] == [
            MessageRole.USER,
            MessageRole.ASSISTANT,
            MessageRole.TOOL_RESULT,
            MessageRole.ASSISTANT,
        ]
        assert calls[0].args[2] == "approve"
        assert calls[1].kwargs["tool_calls"] == [
            {"id": call.id, "name": call.name, "arguments": call.arguments}
        ]
        assert calls[2].args[2] == "removed"
        assert calls[2].kwargs["tool_call_id"] == call.id
        assert calls[3].args[2] == "Done."
        # The reasoner saw the resumed round in the in-memory conversation.
        conversation = seen["conversation"]
        assert [m.role for m in conversation] == [
            MessageRole.USER,
            MessageRole.ASSISTANT,
            MessageRole.TOOL_RESULT,
        ]
        assert conversation[1].tool_calls == [
            {"id": call.id, "name": call.name, "arguments": call.arguments}
        ]
        assert conversation[2].tool_call_id == call.id
        assert conversation[2].content == "removed"
        # The executor is not the gate: the approved call runs through it.
        executor.execute_single.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_approve_for_this_session_sends_the_session_scope(self) -> None:
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "ls"})
        pending = make_pending(call, session_id)
        result = ToolResult(
            tool_call_id=call.id, tool_name=call.name, success=True, output="ok"
        )
        gate = FakeGate(pending=pending, result=result)
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Done."))
        loop, _, _ = make_loop(gate=gate, reasoner=reasoner)

        _ = [
            e
            async for e in loop.stream_chat(session_id, "approve for this session")
        ]

        assert gate.resolve_calls == [
            (session_id, ConsentDecision.APPROVE_SESSION)
        ]

    @pytest.mark.asyncio
    async def test_deny_persists_a_permission_denied_result(self) -> None:
        """deny resumes with a failed result; the host is never called."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "rm -rf /tmp/x"})
        pending = make_pending(call, session_id)
        result = ToolResult(
            tool_call_id=call.id,
            tool_name=call.name,
            success=False,
            error="permission denied: you denied the pending call",
        )
        gate = FakeGate(pending=pending, result=result)
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Understood."))
        executor = MagicMock()
        executor.execute_single = AsyncMock()
        repo = make_repo()
        loop, _, _ = make_loop(
            gate=gate, reasoner=reasoner, executor=executor, repo=repo
        )

        events = [e async for e in loop.stream_chat(session_id, "deny")]

        assert gate.resolve_calls == [(session_id, ConsentDecision.DENY)]
        result_event = next(e for e in events if isinstance(e, ToolResultEvent))
        assert result_event.success is False
        assert "permission denied" in (result_event.error or "")
        calls = repo.add_message.await_args_list
        assert calls[2].args[1] == MessageRole.TOOL_RESULT
        assert calls[2].args[2] == (
            "Error: permission denied: you denied the pending call"
        )
        executor.execute_single.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_an_expired_pending_is_a_denial_without_a_tool_round(self) -> None:
        """An expired pending is answered by the gate as a failed result even
        though its read-only view is None: the human's approval is not dropped.
        There is no call to name, so no tool round is persisted."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "ls"})
        result = ToolResult(
            tool_call_id=call.id,
            tool_name=call.name,
            success=False,
            error="permission denied: the approval expired",
        )
        # The real SidecarToolExecutor: an expired pending reads as None for
        # `pending_consent`, but `resolve_consent` still owes its denial and
        # consumes the pending either way.
        gate = FakeGate(pending=None, result=result)
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Expired."))
        repo = make_repo()
        loop, _, _ = make_loop(gate=gate, reasoner=reasoner, repo=repo)

        events = [e async for e in loop.stream_chat(session_id, "approve")]

        assert gate.resolve_calls == [(session_id, ConsentDecision.APPROVE)]
        tool_events = [
            e for e in events if isinstance(e, (ToolStartEvent, ToolResultEvent))
        ]
        assert [e.event_type for e in tool_events] == ["tool_start", "tool_done"]
        denied = tool_events[1]
        assert isinstance(denied, ToolResultEvent)
        assert denied.tool_call_id == call.id
        assert denied.success is False
        assert denied.error == "permission denied: the approval expired"
        # No tool round: a TOOL_RESULT must answer a tool-call message and the
        # expired pending has no call to name one with. Only the user message
        # and the model's answer are persisted.
        calls = repo.add_message.await_args_list
        assert [c.args[1] for c in calls] == [MessageRole.USER, MessageRole.ASSISTANT]
        assert calls[1].args[2] == "Expired."
        assert all(c.kwargs.get("tool_calls") is None for c in calls)
        # The turn is not lost: the model still runs and the turn ends with done.
        assert isinstance(events[-1], ResponseDoneEvent)
        assert events[-1].message == "Expired."

    @pytest.mark.asyncio
    async def test_no_pending_at_all_leaves_the_turn_unchanged(self) -> None:
        """resolve_consent answers None only when nothing is pending: the turn
        is the plain one, no tool events and no extra messages."""
        session_id = uuid4()
        gate = FakeGate(pending=None, result=None)
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Hello!"))
        repo = make_repo()
        loop, _, _ = make_loop(gate=gate, reasoner=reasoner, repo=repo)

        events = [e async for e in loop.stream_chat(session_id, "approve")]

        assert gate.resolve_calls == [(session_id, ConsentDecision.APPROVE)]
        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        calls = repo.add_message.await_args_list
        assert [c.args[1] for c in calls] == [MessageRole.USER, MessageRole.ASSISTANT]

    @pytest.mark.asyncio
    async def test_a_message_that_is_not_an_answer_leaves_it_pending(self) -> None:
        """A non-answer reaches neither resolve_consent nor the executor."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "ls"})
        pending = make_pending(call, session_id)
        gate = FakeGate(pending=pending)
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Still waiting."))
        executor = MagicMock()
        executor.execute_single = AsyncMock()
        loop, _, _ = make_loop(
            gate=gate, reasoner=reasoner, executor=executor
        )

        events = [e async for e in loop.stream_chat(session_id, "what is the weather?")]

        # Not an answer: the gate is not even read, let alone resolved.
        assert gate.pending_calls == []
        assert gate.resolve_calls == []
        assert gate.pending is pending
        executor.execute_single.assert_not_awaited()
        assert [e.event_type for e in events] == ["thinking", "text", "done"]

    @pytest.mark.asyncio
    async def test_a_gate_that_raises_reading_the_pending_is_a_failed_result(
        self,
    ) -> None:
        """The gate read is inside the try: no gate exception reaches the loop."""
        session_id = uuid4()
        gate = FakeGate(pending_error=RuntimeError("gate gone"))
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("It failed."))
        repo = make_repo()
        loop, _, _ = make_loop(gate=gate, reasoner=reasoner, repo=repo)

        events = [e async for e in loop.stream_chat(session_id, "approve")]

        assert gate.resolve_calls == []
        result_event = next(e for e in events if isinstance(e, ToolResultEvent))
        assert result_event.success is False
        assert "gate gone" in (result_event.error or "")
        assert isinstance(events[-1], ResponseDoneEvent)
        assert events[-1].message == "It failed."

    @pytest.mark.asyncio
    async def test_a_raising_gate_becomes_a_failed_result(self) -> None:
        """A gate that raises never escapes the loop: the turn still answers."""
        session_id = uuid4()
        call = ToolCall(id="call_1", name="shell", arguments={"command": "ls"})
        pending = make_pending(call, session_id)
        gate = FakeGate(pending=pending, error=RuntimeError("socket gone"))
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("It failed."))
        repo = make_repo()
        loop, _, _ = make_loop(gate=gate, reasoner=reasoner, repo=repo)

        events = [e async for e in loop.stream_chat(session_id, "approve")]

        assert gate.resolve_calls == [(session_id, ConsentDecision.APPROVE)]
        result_event = next(e for e in events if isinstance(e, ToolResultEvent))
        assert result_event.success is False
        assert "socket gone" in (result_event.error or "")
        assert isinstance(events[-1], ResponseDoneEvent)
        assert events[-1].message == "It failed."
        calls = repo.add_message.await_args_list
        assert calls[2].args[1] == MessageRole.TOOL_RESULT
        assert "socket gone" in calls[2].args[2]

    @pytest.mark.asyncio
    async def test_no_gate_leaves_the_turn_unchanged(self) -> None:
        """Without a gate wired the turn is the plain one (no consent work)."""
        session_id = uuid4()
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Hello!"))
        loop, _, _ = make_loop(reasoner=reasoner)

        events = [e async for e in loop.stream_chat(session_id, "approve")]

        assert [e.event_type for e in events] == ["thinking", "text", "done"]
        assert isinstance(events[1], TextDeltaEvent)
        assert isinstance(events[0], ThinkingEvent)
