"""Read-only authenticated debug routes (#288, AC-7 / I12).

Drives the real FastAPI app with dependency overrides for auth, the thread
repository and the run repository. The debug API must expose searchable/filterable
hidden threads (including goal/background threads and their internal transcript),
run details and ordered events, require the existing bearer token, and accept
no mutating method.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_run_repository, get_thread_repository
from cortex.main import create_app
from cortex.observability import ObservabilityService, RunKind, RunStatus
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Message,
    MessageRole,
    Session,
    SessionState,
    ThreadKind,
    ThreadPage,
)
from tests.unit.observability.fakes import InMemoryRunRepository

AUTH_HEADERS = {"Authorization": "Bearer dummy-key"}
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class FakeThreadRepository:
    """Hidden-thread store with searchable message content and pagination."""

    def __init__(
        self,
        threads: list[Session] | None = None,
        messages: dict[UUID, list[Message]] | None = None,
    ) -> None:
        self.threads = {thread.id: thread for thread in (threads or [])}
        self.messages = messages or {}
        self.search_calls: list[dict[str, Any]] = []
        self.get_calls: list[UUID] = []
        self.message_calls: list[dict[str, Any]] = []

    async def search_threads(
        self,
        *,
        q: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ThreadPage:
        self.search_calls.append(
            {"q": q, "kind": kind, "state": state, "limit": limit, "before": before}
        )
        matches: list[Session] = []
        for thread in self.threads.values():
            if kind is not None and str(thread.kind) != kind:
                continue
            if state is not None and str(thread.state) != state:
                continue
            if before is not None and not thread.last_activity_at < before:
                continue
            if q:
                needle = q.lower()
                haystack = " ".join(
                    [
                        thread.title or "",
                        thread.summary or "",
                        *(
                            message.content
                            for message in self.messages.get(thread.id, [])
                        ),
                    ]
                ).lower()
                if needle not in haystack:
                    continue
            matches.append(thread)
        matches.sort(key=lambda t: (t.last_activity_at, str(t.id)), reverse=True)
        has_more = len(matches) > limit
        page = matches[:limit]
        return ThreadPage(
            items=page,
            next_before=page[-1].last_activity_at if has_more and page else None,
        )

    async def get_thread_by_id(self, thread_id: UUID) -> Session | None:
        self.get_calls.append(thread_id)
        return self.threads.get(thread_id)

    async def list_thread_messages(
        self,
        thread_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        self.message_calls.append(
            {"thread_id": thread_id, "limit": limit, "before": before}
        )
        rows = [
            message
            for message in self.messages.get(thread_id, [])
            if before is None or message.created_at < before
        ]
        rows.sort(key=lambda m: (m.created_at, str(m.id)))
        return rows[-limit:]


def _thread(
    kind: ThreadKind | str,
    *,
    title: str,
    summary: str | None = None,
    state: SessionState = SessionState.ACTIVE,
    conversation_id: UUID = DEFAULT_CONVERSATION_ID,
    last_activity_at: datetime = NOW,
    created_at: datetime = NOW,
) -> Session:
    return Session(
        id=uuid4(),
        conversation_id=conversation_id,
        kind=kind,
        title=title,
        summary=summary,
        state=state,
        last_activity_at=last_activity_at,
        created_at=created_at,
    )


def _message(
    thread_id: UUID,
    content: str,
    *,
    role: MessageRole = MessageRole.USER,
    run_id: UUID | None = None,
    created_at: datetime = NOW,
) -> Message:
    return Message(
        id=uuid4(),
        session_id=thread_id,
        role=role,
        content=content,
        run_id=run_id,
        created_at=created_at,
    )


def build_client(
    thread_repo: Any,
    run_repo: Any,
    *,
    override_auth: bool = True,
) -> TestClient:
    settings = MagicMock()
    settings.version = "0.1.0"
    with patch("cortex.main.get_settings", return_value=settings):
        app = create_app()
    app.dependency_overrides[get_thread_repository] = lambda: thread_repo
    app.dependency_overrides[get_run_repository] = lambda: run_repo
    if override_auth:
        app.dependency_overrides[get_api_key] = lambda: "dummy-key"
    return TestClient(app)


@pytest.fixture
def seed():
    main = _thread(ThreadKind.MAIN, title="Main", summary="Main thread summary")
    goal = _thread(
        ThreadKind.GOAL,
        title="Audit billing",
        summary="Goal about billing",
        last_activity_at=NOW - timedelta(minutes=1),
    )
    background = _thread(
        ThreadKind.BACKGROUND,
        title="Sync notes",
        summary="Background sync",
        state=SessionState.IDLE,
        last_activity_at=NOW - timedelta(minutes=2),
    )
    topic = _thread(
        ThreadKind.TOPIC,
        title="Travel",
        summary="Trip planning",
        last_activity_at=NOW - timedelta(minutes=3),
    )
    runs = InMemoryRunRepository()
    run_goal_id = uuid4()
    run_bg_id = uuid4()
    goal_run = RunKind.GOAL
    from cortex.observability import Run

    runs.runs[run_goal_id] = Run(
        id=run_goal_id,
        conversation_id=DEFAULT_CONVERSATION_ID,
        thread_id=goal.id,
        kind=goal_run,
        status=RunStatus.COMPLETED,
        stop_reason="responded",
        goal_id=uuid4(),
        started_at=NOW - timedelta(minutes=1),
        ended_at=NOW - timedelta(seconds=30),
        latency_ms=1234,
        prompt_tokens=10,
        completion_tokens=20,
        total_tokens=30,
        created_at=NOW - timedelta(minutes=1),
    )
    runs.runs[run_bg_id] = Run(
        id=run_bg_id,
        conversation_id=DEFAULT_CONVERSATION_ID,
        thread_id=background.id,
        kind=RunKind.BACKGROUND,
        status=RunStatus.FAILED,
        stop_reason="error",
        error="background exploded",
        created_at=NOW - timedelta(minutes=2),
    )
    old_goal_run = Run(
        id=uuid4(),
        conversation_id=DEFAULT_CONVERSATION_ID,
        thread_id=goal.id,
        kind=RunKind.GOAL,
        status=RunStatus.COMPLETED,
        created_at=NOW - timedelta(minutes=5),
    )
    runs.runs[old_goal_run.id] = old_goal_run

    goal_messages = [
        _message(
            goal.id,
            "INTERNAL GOAL TRANSCRIPT invoice issue",
            role=MessageRole.ASSISTANT,
            run_id=run_goal_id,
            created_at=NOW - timedelta(minutes=1),
        )
    ]
    background_messages = [
        _message(
            background.id,
            "INTERNAL BACKGROUND TRANSCRIPT sync details",
            role=MessageRole.ASSISTANT,
            run_id=run_bg_id,
            created_at=NOW - timedelta(minutes=2),
        )
    ]
    threads = FakeThreadRepository(
        [main, goal, background, topic],
        {goal.id: goal_messages, background.id: background_messages},
    )
    # Fill message counts shown in debug summaries.
    for thread in (main, goal, background, topic):
        thread.message_count = len(threads.messages.get(thread.id, []))
    return SimpleSeed(
        threads=threads,
        runs=runs,
        main=main,
        goal=goal,
        background=background,
        topic=topic,
        run_goal_id=run_goal_id,
        run_bg_id=run_bg_id,
        goal_messages=goal_messages,
    )


class SimpleSeed:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class TestDebugAuth:
    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/debug/threads"),
            ("GET", "/debug/threads/{thread_id}"),
            ("GET", "/debug/runs/{run_id}"),
            ("GET", "/debug/runs/{run_id}/events"),
        ],
    )
    def test_debug_routes_require_bearer_auth(self, seed, method, path):
        thread_id = seed.goal.id
        run_id = seed.run_goal_id
        client = build_client(seed.threads, seed.runs, override_auth=False)
        url = path.format(thread_id=thread_id, run_id=run_id)

        missing = client.request(method, url)
        invalid = client.request(method, url, headers={"Authorization": "Bearer nope"})
        malformed = client.request(method, url, headers={"Authorization": "Basic abc"})

        assert missing.status_code == 401, missing.text
        assert invalid.status_code == 401, invalid.text
        assert malformed.status_code == 401, malformed.text
        assert missing.json()["detail"]["error"] == "unauthorized"
        assert seed.threads.search_calls == []
        assert seed.threads.get_calls == []
        assert seed.threads.message_calls == []


class TestDebugThreadsList:
    def test_lists_hidden_goal_and_background_threads_with_summary_shape(self, seed):
        client = build_client(seed.threads, seed.runs)

        response = client.get("/debug/threads", headers=AUTH_HEADERS)

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"items", "next_before"}
        assert seed.threads.search_calls[-1] == {
            "q": None,
            "kind": None,
            "state": None,
            "limit": 50,
            "before": None,
        }
        items = body["items"]
        assert {item["id"] for item in items} >= {
            str(seed.goal.id),
            str(seed.background.id),
            str(seed.topic.id),
        }
        goal_summary = next(item for item in items if item["id"] == str(seed.goal.id))
        assert set(goal_summary) == {
            "id",
            "conversation_id",
            "kind",
            "state",
            "title",
            "summary",
            "message_count",
            "run_count",
            "last_activity_at",
            "created_at",
        }
        assert goal_summary["kind"] == "goal"
        assert goal_summary["state"] == "active"
        assert goal_summary["title"] == "Audit billing"
        assert goal_summary["summary"] == "Goal about billing"
        assert goal_summary["message_count"] == 1
        assert goal_summary["run_count"] == 2

        bg_summary = next(
            item for item in items if item["id"] == str(seed.background.id)
        )
        assert bg_summary["kind"] == "background"
        assert bg_summary["state"] == "idle"
        assert bg_summary["run_count"] == 1

    def test_search_covers_title_summary_and_message_content(self, seed):
        client = build_client(seed.threads, seed.runs)

        by_title = client.get(
            "/debug/threads", params={"q": "Audit billing"}, headers=AUTH_HEADERS
        )
        by_summary = client.get(
            "/debug/threads", params={"q": "Trip planning"}, headers=AUTH_HEADERS
        )
        by_message = client.get(
            "/debug/threads",
            params={"q": "INTERNAL GOAL TRANSCRIPT"},
            headers=AUTH_HEADERS,
        )

        assert by_title.status_code == 200, by_title.text
        assert [i["id"] for i in by_title.json()["items"]] == [str(seed.goal.id)]
        assert [i["id"] for i in by_summary.json()["items"]] == [str(seed.topic.id)]
        assert [i["id"] for i in by_message.json()["items"]] == [str(seed.goal.id)]
        assert seed.threads.search_calls[-1]["q"] == "INTERNAL GOAL TRANSCRIPT"

    def test_filters_kind_state_limit_and_before(self, seed):
        client = build_client(seed.threads, seed.runs)

        goal_only = client.get(
            "/debug/threads", params={"kind": "goal"}, headers=AUTH_HEADERS
        ).json()["items"]
        assert [item["id"] for item in goal_only] == [str(seed.goal.id)]

        idle_only = client.get(
            "/debug/threads", params={"state": "idle"}, headers=AUTH_HEADERS
        ).json()["items"]
        assert [item["id"] for item in idle_only] == [str(seed.background.id)]

        before = (NOW - timedelta(minutes=1, seconds=30)).isoformat()
        paged = client.get(
            "/debug/threads",
            params={"limit": 1, "before": before},
            headers=AUTH_HEADERS,
        )
        assert paged.status_code == 200, paged.text
        body = paged.json()
        assert len(body["items"]) == 1
        assert body["next_before"] is not None
        assert seed.threads.search_calls[-1]["limit"] == 1

        limited = client.get(
            "/debug/threads", params={"limit": 2}, headers=AUTH_HEADERS
        )
        assert limited.status_code == 200
        assert len(limited.json()["items"]) == 2
        assert limited.json()["next_before"] is not None

    @pytest.mark.parametrize(
        "params",
        [
            {"limit": 0},
            {"limit": 201},
            {"kind": "bogus"},
            {"state": "bogus"},
            {"before": "not-a-date"},
        ],
    )
    def test_malformed_filters_return_422(self, seed, params):
        client = build_client(seed.threads, seed.runs)
        response = client.get("/debug/threads", params=params, headers=AUTH_HEADERS)
        assert response.status_code == 422, response.text


class TestDebugThreadDetail:
    def test_thread_detail_exposes_summary_runs_newest_first_and_internal_transcript(
        self, seed
    ):
        client = build_client(seed.threads, seed.runs)

        response = client.get(
            f"/debug/threads/{seed.goal.id}", headers=AUTH_HEADERS
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"thread", "runs", "messages"}
        assert body["thread"]["id"] == str(seed.goal.id)
        assert body["thread"]["kind"] == "goal"
        assert body["thread"]["message_count"] == 1
        assert body["thread"]["run_count"] == 2
        assert len(body["runs"]) == 2
        run_ids = [run["id"] for run in body["runs"]]
        assert run_ids[0] == str(seed.run_goal_id)
        assert len(body["messages"]) == 1
        message = body["messages"][0]
        assert set(message) >= {
            "id",
            "thread_id",
            "run_id",
            "role",
            "content",
            "tool_calls",
            "tool_call_id",
            "created_at",
        }
        assert message["thread_id"] == str(seed.goal.id)
        assert message["run_id"] == str(seed.run_goal_id)
        assert "INTERNAL GOAL TRANSCRIPT" in message["content"]
        assert seed.threads.message_calls[-1]["thread_id"] == seed.goal.id
        assert seed.threads.message_calls[-1]["limit"] == 50
        assert seed.threads.message_calls[-1]["before"] is None

    def test_thread_detail_pagination_and_404(self, seed):
        client = build_client(seed.threads, seed.runs)

        before = seed.goal_messages[0].created_at + timedelta(seconds=1)
        response = client.get(
            f"/debug/threads/{seed.goal.id}",
            params={"limit": 1, "before": before.isoformat()},
            headers=AUTH_HEADERS,
        )
        assert response.status_code == 200, response.text
        assert seed.threads.message_calls[-1]["limit"] == 1
        assert seed.threads.message_calls[-1]["before"] is not None

        missing = client.get(f"/debug/threads/{uuid4()}", headers=AUTH_HEADERS)
        assert missing.status_code == 404, missing.text
        assert missing.json()["detail"] == {
            "error": "not_found",
            "detail": "Thread not found",
        }

        malformed = client.get(
            f"/debug/threads/{seed.goal.id}",
            params={"limit": 201},
            headers=AUTH_HEADERS,
        )
        assert malformed.status_code == 422


class TestDebugRunsAndEvents:
    def test_run_detail_shape_and_404(self, seed):
        client = build_client(seed.threads, seed.runs)

        response = client.get(f"/debug/runs/{seed.run_goal_id}", headers=AUTH_HEADERS)

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"run"}
        run = body["run"]
        assert set(run) == {
            "id",
            "conversation_id",
            "thread_id",
            "kind",
            "status",
            "stop_reason",
            "goal_id",
            "started_at",
            "ended_at",
            "latency_ms",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "error",
            "metadata",
        }
        assert run["id"] == str(seed.run_goal_id)
        assert run["thread_id"] == str(seed.goal.id)
        assert run["kind"] == "goal"
        assert run["status"] == "completed"
        assert run["prompt_tokens"] == 10
        assert run["completion_tokens"] == 20
        assert run["total_tokens"] == 30

        missing = client.get(f"/debug/runs/{uuid4()}", headers=AUTH_HEADERS)
        assert missing.status_code == 404, missing.text
        assert missing.json()["detail"] == {
            "error": "not_found",
            "detail": "Run not found",
        }

    @pytest.mark.asyncio
    async def test_run_events_are_ordered_filterable_and_404_when_run_missing(self):
        seed_repo = InMemoryRunRepository()
        service = ObservabilityService(repository=seed_repo)
        run = await service.start_run(
            DEFAULT_CONVERSATION_ID, uuid4(), "chat"
        )
        await service.record(run.id, "run_started", {})
        await service.record(run.id, "prompt", {"messages": []})
        await service.record(run.id, "model_response", {"decision": "respond"})
        thread_repo = FakeThreadRepository()
        client = build_client(thread_repo, seed_repo)

        response = client.get(f"/debug/runs/{run.id}/events", headers=AUTH_HEADERS)
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"events", "next_after_seq"}
        events = body["events"]
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert [event["event_type"] for event in events] == [
            "run_started",
            "prompt",
            "model_response",
        ]
        first = events[0]
        assert set(first) == {
            "id",
            "run_id",
            "conversation_id",
            "thread_id",
            "seq",
            "event_type",
            "payload",
            "created_at",
        }
        assert first["run_id"] == str(run.id)
        assert first["conversation_id"] == str(run.conversation_id)
        assert first["thread_id"] == str(run.thread_id)

        filtered = client.get(
            f"/debug/runs/{run.id}/events",
            params={"after_seq": 1, "limit": 1},
            headers=AUTH_HEADERS,
        )
        assert filtered.status_code == 200, filtered.text
        filtered_body = filtered.json()
        assert [event["seq"] for event in filtered_body["events"]] == [2]
        assert filtered_body["next_after_seq"] == 2

        tail = client.get(
            f"/debug/runs/{run.id}/events",
            params={"after_seq": 2},
            headers=AUTH_HEADERS,
        )
        assert [event["seq"] for event in tail.json()["events"]] == [3]
        assert tail.json()["next_after_seq"] is None

        missing = client.get(f"/debug/runs/{uuid4()}/events", headers=AUTH_HEADERS)
        assert missing.status_code == 404, missing.text
        malformed = client.get(
            f"/debug/runs/{run.id}/events",
            params={"limit": 2001},
            headers=AUTH_HEADERS,
        )
        assert malformed.status_code == 422


class TestDebugRoutesReadOnly:
    @pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
    @pytest.mark.parametrize(
        "path",
        [
            "/debug/threads",
            "/debug/threads/{thread_id}",
            "/debug/runs/{run_id}",
            "/debug/runs/{run_id}/events",
        ],
    )
    def test_no_mutating_method_is_accepted(self, seed, method, path):
        client = build_client(seed.threads, seed.runs)
        url = path.format(thread_id=seed.goal.id, run_id=seed.run_goal_id)

        response = client.request(method, url, headers=AUTH_HEADERS)

        assert response.status_code == 405, (method, url, response.status_code, response.text)
        assert seed.threads.search_calls == []
        assert seed.threads.get_calls == []
        assert seed.runs.events == []
