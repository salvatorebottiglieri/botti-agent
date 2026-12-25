"""Route and collector tests for the admin status surface (#245).

The routes are driven through the real FastAPI app; only auth and the app-state
dict are overridden. ``collect_status`` is exercised directly with fake
subsystems and a recording DB pool so no Postgres or network is touched.
"""

from __future__ import annotations

import json
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_app_state, get_db_pool
from cortex.api.main import create_api_app
from cortex.config.models import Settings
from cortex.llm.circuit_breaker import CircuitBreaker
from cortex.llm.wrapper import CircuitBreakerLLMClient
from cortex.services.tool_executor import (
    CircuitBreaker as ToolCircuitBreaker,
)
from cortex.services.tool_executor import (
    ServiceExecutionMetrics,
)


def _settings(tmp_path: Any, **overrides: Any) -> Settings:
    safety_dir = tmp_path / "safety"
    values: dict[str, Any] = {
        "llm": {"api_key": "secret-key-should-not-leak", "model": "test-model"},
        "trace": {"sidecar_url": "http://trace.test"},
        "safety": {"store_dir": str(safety_dir)},
    }
    values.update(overrides)
    return Settings(**values)


class FakeConnection:
    def __init__(self, pool: FakePool) -> None:
        self._pool = pool

    async def fetchval(self, query: str, *args: Any) -> Any:
        self._pool.queries.append(query)
        if query.strip().upper() == "SELECT 1":
            return 1
        return None

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any]:
        self._pool.queries.append(query)
        return {"total": self._pool.total, "online": self._pool.online}

    async def fetch(self, query: str, *args: Any) -> list[Any]:
        self._pool.queries.append(query)
        return []

    async def execute(self, query: str, *args: Any) -> str:
        self._pool.queries.append(query)
        return "OK"


class FakePool:
    """Tracks every SQL statement; ``SELECT 1`` succeeds, minions answers counts."""

    def __init__(self, total: int = 3, online: int = 2) -> None:
        self.queries: list[str] = []
        self.total = total
        self.online = online

    def acquire(self) -> AbstractAsyncContextManager[FakeConnection]:
        pool = self

        class _Acquire:
            async def __aenter__(self) -> FakeConnection:
                return FakeConnection(pool)

            async def __aexit__(self, *exc: Any) -> bool:
                return False

        return _Acquire()

    def get_min_size(self) -> int:
        return 2

    def get_max_size(self) -> int:
        return 20

    def get_size(self) -> int:
        return 3


class FakeStatsPool:
    """Fake asyncpg pool serving fixed per-table rows and recording queries."""

    def __init__(self, *, fail_on: str | None = None) -> None:
        self.queries: list[str] = []
        self.fail_on = fail_on
        self.sessions_total = 4
        self.sessions_active = 1
        self.sessions_ended = 3
        self.messages_total = 12
        self.recent_sessions: list[dict[str, Any]] = [
            {
                "id": UUID("00000000-0000-0000-0000-000000000001"),
                "state": "active",
                "last_activity_at": datetime(2026, 12, 25, 10, 0, tzinfo=UTC),
            }
        ]
        self.goal_statuses = [
            {"status": "pending", "count": 2},
            {"status": "completed", "count": 3},
        ]
        self.recent_goals: list[dict[str, Any]] = [
            {
                "id": UUID("00000000-0000-0000-0000-000000000002"),
                "status": "running",
                "description": "build the admin stats",
            }
        ]
        self.facts = 10
        self.concepts = 4
        self.evidence = 20
        self.cpt_cells = 6
        self.cpt_samples = 42
        self.rules_statuses = [
            {"state": "staging", "count": 1},
            {"state": "definitive", "count": 2},
        ]
        self.rule_uses = 7
        self.queued_feedback = 2
        self.minions_total = 2
        self.minions_online = 1
        self.minion_rows: list[dict[str, Any]] = [
            {
                "minion_id": "laptop-1",
                "last_heartbeat_at": datetime(2026, 12, 25, 11, 0, tzinfo=UTC),
            },
            {"minion_id": "phone-1", "last_heartbeat_at": None},
        ]
        self.loop_events = 9
        self.oldest_event = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
        self.newest_event = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
        self.tokens_total = 5
        self.tokens_active = 4
        self.tokens_revoked = 1

    def _result(self, query: str) -> Any:
        normalized = " ".join(query.upper().split())
        if self.fail_on and self.fail_on.upper() in normalized:
            raise RuntimeError(f"{self.fail_on} exploded")
        if "FROM SESSIONS" in normalized:
            if "ORDER BY" in normalized:
                return self.recent_sessions
            return {
                "total": self.sessions_total,
                "active": self.sessions_active,
                "ended": self.sessions_ended,
                "messages": self.messages_total,
            }
        if "FROM GOALS" in normalized:
            if "GROUP BY" in normalized:
                return self.goal_statuses
            return self.recent_goals
        if "FROM BN_CPTS" in normalized:
            return {"cells": self.cpt_cells, "samples": self.cpt_samples}
        if "FROM FACTS" in normalized:
            return {
                "facts": self.facts,
                "concepts": self.concepts,
                "evidence": self.evidence,
            }
        if "FROM RULES" in normalized:
            return self.rules_statuses
        if "FROM RULE_USES" in normalized:
            return {"uses": self.rule_uses, "queued_feedback": self.queued_feedback}
        if "FROM MINIONS" in normalized:
            if "ORDER BY" in normalized:
                return self.minion_rows
            return {"total": self.minions_total, "online": self.minions_online}
        if "FROM LOOP_EVENTS" in normalized:
            return {
                "total": self.loop_events,
                "oldest": self.oldest_event,
                "newest": self.newest_event,
            }
        if "FROM API_KEYS" in normalized:
            return {
                "total": self.tokens_total,
                "active": self.tokens_active,
                "revoked": self.tokens_revoked,
            }
        return {}

    def acquire(self) -> AbstractAsyncContextManager[FakeStatsConnection]:
        pool = self

        class _Acquire:
            async def __aenter__(self) -> FakeStatsConnection:
                return FakeStatsConnection(pool)

            async def __aexit__(self, *exc: Any) -> bool:
                return False

        return _Acquire()


class FakeStatsConnection:
    def __init__(self, pool: FakeStatsPool) -> None:
        self._pool = pool

    async def fetchrow(self, query: str, *args: Any) -> Any:
        self._pool.queries.append(query)
        result = self._pool._result(query)
        return result if isinstance(result, dict) else None

    async def fetch(self, query: str, *args: Any) -> Any:
        self._pool.queries.append(query)
        result = self._pool._result(query)
        return result if isinstance(result, list) else []

    async def fetchval(self, query: str, *args: Any) -> Any:
        self._pool.queries.append(query)
        result = self._pool._result(query)
        if isinstance(result, dict):
            return next(iter(result.values()), None)
        return None

    async def execute(self, query: str, *args: Any) -> str:
        self._pool.queries.append(query)
        return "OK"


class FakeEventBus:
    def __init__(
        self, *, running: bool = True, subscriptions: int = 4, published: int = 7
    ) -> None:
        self._running = running
        self._subscriptions = subscriptions
        self._published = published
        self.calls = 0

    def status(self) -> dict[str, Any]:
        self.calls += 1
        return {
            "running": self._running,
            "subscriptions": self._subscriptions,
            "published": self._published,
        }


class RaisingEventBus:
    def status(self) -> dict[str, Any]:
        raise RuntimeError("bus exploded")


class FakeMinionService:
    def __init__(self, connected: bool = True) -> None:
        self._connected = connected

    def is_connected(self) -> bool:
        return self._connected


class FakeTask:
    def __init__(self, *, done: bool = False, cancelled: bool = False, exc: Any = None) -> None:
        self._done = done
        self._cancelled = cancelled
        self._exc = exc

    def done(self) -> bool:
        return self._done or self._cancelled

    def cancelled(self) -> bool:
        return self._cancelled

    def exception(self) -> Any:
        return self._exc


class FakeToolExecutorService:
    def __init__(self, state: ToolCircuitBreaker | None = None) -> None:
        self.circuit_breaker = ToolCircuitBreaker()
        if state is not None:
            self.circuit_breaker.state = state
        self.metrics = ServiceExecutionMetrics()


def _state(
    tmp_path: Any,
    *,
    safety_files: bool = False,
    event_bus: Any = None,
    minion_connected: bool = True,
    tool_state: Any = None,
) -> dict[str, Any]:
    safety_dir = tmp_path / "safety"
    if safety_files:
        backups = safety_dir / "backups"
        backups.mkdir(parents=True)
        (backups / "cortex-20261225T100000Z.dump").write_bytes(b"a")
        (backups / "cortex-20261225T110000Z.dump").write_bytes(b"b")
        (safety_dir / "journal.jsonl").write_text(
            '{"id": "1"}\n{"id": "2"}\n', encoding="utf-8"
        )
    return {
        "db_pool": FakePool(),
        "event_bus": event_bus if event_bus is not None else FakeEventBus(),
        "minion_service": FakeMinionService(minion_connected),
        "llm_client": None,
        "rule_llm_client": CircuitBreakerLLMClient(object(), CircuitBreaker(), "rules"),
        "tool_executor_service": FakeToolExecutorService(tool_state),
        "background_tasks": {
            "evidence_sweep": FakeTask(),
            "feedback_drain": FakeTask(),
            "pattern_scan": FakeTask(),
            "abduction": FakeTask(),
        },
    }


@pytest.fixture
def probe_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Replace the HTTP probe with a fake that records calls and answers 200."""
    from cortex.api import admin_status

    calls: list[dict[str, Any]] = []

    async def fake_probe(
        url: str,
        *,
        timeout: float,
        socket_path: str | None = None,
    ) -> int:
        calls.append({"url": url, "timeout": timeout, "socket_path": socket_path})
        return 200

    monkeypatch.setattr(admin_status, "_probe_http", fake_probe)
    return calls


def _client(state: dict[str, Any], settings: Settings) -> TestClient:
    app = create_api_app(settings)
    app.dependency_overrides[get_api_key] = lambda: "dummy-key"
    app.dependency_overrides[get_app_state] = lambda: state
    app.dependency_overrides[get_db_pool] = lambda: state["db_pool"]
    return TestClient(app)


ROUTE_HEADERS = {"Authorization": "Bearer dummy-key"}


def test_admin_json_routes_require_bearer_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Any):
    """A missing, malformed or unknown token answers 401 and leaks no data."""
    monkeypatch.setattr("cortex.api.dependencies._app_state", None)
    app = create_api_app(_settings(tmp_path))
    app.dependency_overrides[get_app_state] = lambda: {}
    app.dependency_overrides[get_db_pool] = lambda: FakeStatsPool()
    client = TestClient(app)
    for path in ("/admin/status", "/admin/stats", "/admin/config"):
        for headers in (
            {},
            {"Authorization": "Bearer not-a-real-token"},
            {"Authorization": "Basic abc"},
        ):
            response = client.get(path, headers=headers)
            assert response.status_code == 401, (path, headers, response.text)
            body = response.json()
            assert "subsystems" not in body
            assert "sessions" not in body
            assert "generated_at" not in body
            assert "sections" not in body
            assert "config_file" not in body
    for headers in (
        {},
        {"Authorization": "Bearer not-a-real-token"},
        {"Authorization": "Basic abc"},
    ):
        response = client.put(
            "/admin/config",
            headers=headers,
            json={"changes": {"trace.retention_days": 60}},
        )
        assert response.status_code == 401, (headers, response.text)
        body = response.json()
        assert "config_file" not in body
        assert "changed" not in body


def test_admin_page_serves_html_without_token(tmp_path: Any):
    """The shell carries no data and needs no token."""
    client = TestClient(create_api_app(_settings(tmp_path)))
    response = client.get("/admin")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Cortex Admin" in response.text


@pytest.mark.asyncio
async def test_collect_status_reports_every_subsystem(
    tmp_path: Any, probe_calls: list[dict[str, Any]]
):
    from cortex.api.admin_status import collect_status

    state = _state(tmp_path, safety_files=True)
    settings = _settings(tmp_path)

    body = await collect_status(state, settings, process_started_at=1.0)

    assert body["status"] == "healthy"
    assert body["version"] == settings.version
    assert isinstance(body["timestamp"], str)
    assert set(body["subsystems"]) == {
        "database",
        "event_bus",
        "mqtt",
        "minions",
        "llm",
        "circuit_breakers",
        "background_tasks",
        "trace_sidecar",
        "host_access",
        "safety_store",
    }

    database = body["subsystems"]["database"]
    assert database["status"] == "healthy"
    assert isinstance(database["latency_ms"], float)
    assert database["detail"]["pool_min"] == 2
    assert database["detail"]["pool_max"] == 20
    assert database["detail"]["pool_size"] == 3

    assert body["subsystems"]["event_bus"] == {
        "status": "healthy",
        "detail": {"running": True, "subscriptions": 4, "published": 7},
    }
    assert body["subsystems"]["mqtt"] == {
        "status": "healthy",
        "detail": {"connected": True},
    }
    assert body["subsystems"]["minions"] == {
        "status": "healthy",
        "detail": {"total": 3, "online": 2, "offline": 1},
    }
    assert body["subsystems"]["llm"] == {
        "status": "healthy",
        "detail": {
            "provider": "openai",
            "model": "test-model",
            "api_key_configured": True,
        },
    }
    breakers = body["subsystems"]["circuit_breakers"]
    assert breakers["status"] == "healthy"
    assert breakers["detail"]["llm"] == [
        {"module": "rules", "state": "closed", "retry_after_s": None}
    ]
    assert breakers["detail"]["tools"]["state"] == "closed"
    assert breakers["detail"]["tools"]["failure_count"] == 0
    assert set(breakers["detail"]["tools"]["metrics"]) >= {
        "total_calls",
        "successful_calls",
        "failed_calls",
        "rejected_calls",
        "circuit_open_rejections",
    }
    assert body["subsystems"]["background_tasks"]["detail"] == {
        "evidence_sweep": "running",
        "feedback_drain": "running",
        "pattern_scan": "running",
        "abduction": "running",
    }
    assert body["subsystems"]["trace_sidecar"]["detail"]["url"] == "http://trace.test"
    assert body["subsystems"]["host_access"]["status"] == "unknown"
    assert body["subsystems"]["host_access"]["detail"]["reachable"] is None
    assert body["subsystems"]["safety_store"] == {
        "status": "healthy",
        "detail": {"readable": True, "backups": 2, "journal_entries": 2},
    }
    assert any(call["url"] == "http://trace.test/health" for call in probe_calls)
    trace_call = next(c for c in probe_calls if c["url"] == "http://trace.test/health")
    assert 0 < trace_call["timeout"] <= 2.0


@pytest.mark.asyncio
async def test_one_failing_collector_degrades_only_its_entry(
    tmp_path: Any, probe_calls: list[dict[str, Any]]
):
    from cortex.api.admin_status import collect_status

    state = _state(tmp_path, event_bus=RaisingEventBus())

    body = await collect_status(state, _settings(tmp_path), process_started_at=1.0)

    assert body["status"] == "unhealthy"
    assert body["subsystems"]["event_bus"]["status"] == "unhealthy"
    assert "bus exploded" in body["subsystems"]["event_bus"]["detail"]["error"]
    assert body["subsystems"]["database"]["status"] == "healthy"
    assert body["subsystems"]["llm"]["status"] == "healthy"
    assert set(body["subsystems"]) == {
        "database",
        "event_bus",
        "mqtt",
        "minions",
        "llm",
        "circuit_breakers",
        "background_tasks",
        "trace_sidecar",
        "host_access",
        "safety_store",
    }


@pytest.mark.asyncio
async def test_host_access_section_reports_only_enabled_and_reachable(
    tmp_path: Any, probe_calls: list[dict[str, Any]]
):
    from cortex.api.admin_status import collect_status

    socket_path = tmp_path / "access.sock"
    socket_path.write_text("", encoding="utf-8")
    token_file = tmp_path / "access-token"
    token_file.write_text("token-secret-value", encoding="utf-8")
    # Files the admin collector must never open or return.
    policy = tmp_path / "access-policy.yaml"
    policy.write_text("policy-secret-sentinel", encoding="utf-8")
    audit = tmp_path / "access-audit.jsonl"
    audit.write_text("audit-secret-sentinel", encoding="utf-8")

    settings = _settings(
        tmp_path,
        access={
            "enabled": True,
            "socket": str(socket_path),
            "token_file": str(token_file),
        },
    )
    state = _state(tmp_path)

    body = await collect_status(state, settings, process_started_at=1.0)
    host_access = body["subsystems"]["host_access"]

    assert host_access["status"] == "healthy"
    assert set(host_access["detail"]) == {"enabled", "socket", "token_file", "reachable"}
    assert host_access["detail"] == {
        "enabled": True,
        "socket": True,
        "token_file": True,
        "reachable": True,
    }
    host_calls = [call for call in probe_calls if call["url"].endswith("/v1/health")]
    assert len(host_calls) == 1
    assert host_calls[0]["socket_path"] == str(socket_path)
    rendered = repr(body)
    assert "token-secret-value" not in rendered
    assert "policy-secret-sentinel" not in rendered
    assert "audit-secret-sentinel" not in rendered


@pytest.mark.asyncio
async def test_host_access_disabled_skips_probe(
    tmp_path: Any, probe_calls: list[dict[str, Any]]
):
    from cortex.api.admin_status import collect_status

    state = _state(tmp_path)
    body = await collect_status(state, _settings(tmp_path), process_started_at=1.0)
    host_access = body["subsystems"]["host_access"]

    assert host_access["status"] == "unknown"
    assert host_access["detail"]["enabled"] is False
    assert host_access["detail"]["reachable"] is None
    assert not [call for call in probe_calls if call["url"].endswith("/v1/health")]


def test_admin_read_paths_issue_only_selects(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, probe_calls: list[dict[str, Any]]
):
    """The status and stats routes are read-only on Postgres: every statement is a SELECT."""
    from cortex.api.routes import admin_panel

    settings = _settings(tmp_path)
    state = _state(tmp_path, safety_files=True)
    client = _client(state, settings)
    monkeypatch.setattr(admin_panel, "get_settings", lambda: settings)

    for path in ("/admin/status", "/admin/stats"):
        response = client.get(path, headers=ROUTE_HEADERS)
        assert response.status_code == 200, (path, response.text)

    pool: FakePool = state["db_pool"]
    assert pool.queries, "the admin routes did not probe the database"
    assert any("FROM GOALS" in " ".join(q.upper().split()) for q in pool.queries)
    for query in pool.queries:
        normalized = " ".join(query.upper().split())
        assert normalized.startswith("SELECT"), query
        assert "SELECT *" not in normalized, query
        assert not any(
            word in normalized
            for word in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE ")
        ), query


@pytest.mark.asyncio
async def test_collect_stats_reports_every_section(tmp_path: Any):
    from cortex.api.admin_stats import collect_stats

    settings = _settings(tmp_path)
    body = await collect_stats(FakeStatsPool(), settings)

    assert set(body) == {
        "generated_at",
        "sessions",
        "goals",
        "memory",
        "rules",
        "minions",
        "traces",
        "safety",
        "tokens",
    }
    assert isinstance(body["generated_at"], str)
    json.dumps(body)
    assert body["sessions"] == {
        "total": 4,
        "active": 1,
        "ended": 3,
        "messages": 12,
        "recent": [
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "state": "active",
                "last_activity_at": "2026-12-25T10:00:00+00:00",
            }
        ],
    }
    assert body["goals"] == {
        "total": 5,
        "by_status": {"pending": 2, "completed": 3},
        "recent": [
            {
                "id": "00000000-0000-0000-0000-000000000002",
                "status": "running",
                "description": "build the admin stats",
            }
        ],
    }
    assert body["memory"] == {
        "facts": 10,
        "concepts": 4,
        "evidence": 20,
        "cpt_cells": 6,
        "cpt_samples": 42,
    }
    assert body["rules"] == {
        "total": 3,
        "by_status": {"staging": 1, "definitive": 2},
        "uses": 7,
        "queued_feedback": 2,
    }
    assert body["minions"] == {
        "total": 2,
        "online": 1,
        "offline": 1,
        "items": [
            {
                "minion_id": "laptop-1",
                "state": "online",
                "last_heartbeat_at": "2026-12-25T11:00:00+00:00",
            },
            {"minion_id": "phone-1", "state": "offline", "last_heartbeat_at": None},
        ],
    }
    assert body["traces"] == {
        "loop_events": 9,
        "oldest": "2026-12-20T00:00:00+00:00",
        "newest": "2026-12-25T00:00:00+00:00",
        "retention_days": settings.trace.retention_days,
    }
    assert body["tokens"] == {"total": 5, "active": 4, "revoked": 1}
    assert body["safety"] == {
        "backups": 0,
        "latest_backup": None,
        "snapshots": 0,
        "journal_entries": 0,
        "recent_journal": [],
        "latest_backups": [],
    }


@pytest.mark.asyncio
async def test_collect_stats_reads_safety_store(tmp_path: Any):
    from cortex.api.admin_stats import collect_stats

    safety_dir = tmp_path / "safety"
    backups = safety_dir / "backups"
    backups.mkdir(parents=True)
    for name in (
        "cortex-20261224T100000Z.dump",
        "cortex-20261225T100000Z.dump",
        "cortex-20261225T110000Z.dump",
        "cortex-20261225T110000Z-1.dump",
    ):
        (backups / name).write_bytes(b"x")
    snapshots = safety_dir / "snapshots"
    (snapshots / "entry1").mkdir(parents=True)
    (snapshots / "entry2").mkdir()
    lines = [json.dumps({"id": str(i), "action": "file_write"}) for i in range(25)]
    (safety_dir / "journal.jsonl").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )

    body = await collect_stats(FakeStatsPool(), _settings(tmp_path))
    safety = body["safety"]

    assert safety["backups"] == 4
    assert safety["latest_backup"] == "cortex-20261225T110000Z-1.dump"
    assert safety["snapshots"] == 2
    assert safety["journal_entries"] == 25
    assert len(safety["recent_journal"]) == 20
    assert [entry["id"] for entry in safety["recent_journal"]][:2] == ["24", "23"]
    assert safety["latest_backups"] == [
        "cortex-20261225T110000Z-1.dump",
        "cortex-20261225T110000Z.dump",
        "cortex-20261225T100000Z.dump",
        "cortex-20261224T100000Z.dump",
    ]


@pytest.mark.asyncio
async def test_collect_stats_missing_safety_store_is_empty(tmp_path: Any):
    from cortex.api.admin_stats import collect_stats

    safety_dir = tmp_path / "missing-safety"
    settings = _settings(tmp_path, safety={"store_dir": str(safety_dir)})

    body = await collect_stats(FakeStatsPool(), settings)

    assert body["safety"] == {
        "backups": 0,
        "latest_backup": None,
        "snapshots": 0,
        "journal_entries": 0,
        "recent_journal": [],
        "latest_backups": [],
    }
    assert not safety_dir.exists()


@pytest.mark.asyncio
async def test_collect_stats_one_failing_section_is_unavailable(tmp_path: Any):
    from cortex.api.admin_stats import collect_stats

    body = await collect_stats(FakeStatsPool(fail_on="FROM GOALS"), _settings(tmp_path))

    assert set(body["goals"]) == {"unavailable"}
    assert "exploded" in body["goals"]["unavailable"]
    assert body["sessions"]["total"] == 4
    assert body["memory"]["facts"] == 10
    assert body["rules"]["total"] == 3
    assert body["minions"]["total"] == 2
    assert body["traces"]["loop_events"] == 9
    assert body["tokens"]["total"] == 5
    assert "unavailable" not in body["safety"]


@pytest.mark.asyncio
async def test_collect_stats_failing_safety_section_is_unavailable(tmp_path: Any):
    from cortex.api.admin_stats import collect_stats

    safety_dir = tmp_path / "safety"
    (safety_dir / "journal.jsonl").mkdir(parents=True)

    body = await collect_stats(FakeStatsPool(), _settings(tmp_path))

    assert set(body["safety"]) == {"unavailable"}
    assert body["sessions"]["total"] == 4
    assert body["tokens"]["total"] == 5


@pytest.mark.asyncio
async def test_collect_stats_bounds_recent_lists(tmp_path: Any):
    from cortex.api.admin_stats import collect_stats

    pool = FakeStatsPool()
    pool.recent_sessions = [
        {"id": UUID(int=i), "state": "active", "last_activity_at": None}
        for i in range(1, 16)
    ]
    pool.recent_goals = [
        {"id": UUID(int=i + 100), "status": "pending", "description": f"goal {i}"}
        for i in range(1, 16)
    ]
    pool.minion_rows = [
        {"minion_id": f"m-{i}", "last_heartbeat_at": None} for i in range(1, 16)
    ]
    safety_dir = tmp_path / "safety"
    backups = safety_dir / "backups"
    backups.mkdir(parents=True)
    for i in range(1, 13):
        (backups / f"cortex-20261225T11{i:02d}00Z.dump").write_bytes(b"x")
    lines = [json.dumps({"id": str(i)}) for i in range(25)]
    (safety_dir / "journal.jsonl").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )

    body = await collect_stats(pool, _settings(tmp_path))

    assert len(body["sessions"]["recent"]) == 10
    assert len(body["goals"]["recent"]) == 10
    assert len(body["minions"]["items"]) == 10
    assert len(body["safety"]["latest_backups"]) == 10
    assert len(body["safety"]["recent_journal"]) == 20
    assert body["safety"]["latest_backup"] == "cortex-20261225T111200Z.dump"


def test_admin_stats_route_returns_stats(monkeypatch: pytest.MonkeyPatch, tmp_path: Any):
    from cortex.api.routes import admin_panel

    settings = _settings(tmp_path)
    pool = FakeStatsPool()
    app = create_api_app(settings)
    app.dependency_overrides[get_api_key] = lambda: "dummy-key"
    app.dependency_overrides[get_db_pool] = lambda: pool
    monkeypatch.setattr(admin_panel, "get_settings", lambda: settings)
    client = TestClient(app)

    response = client.get("/admin/stats", headers=ROUTE_HEADERS)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sessions"]["total"] == 4
    assert body["goals"]["total"] == 5
    assert body["tokens"]["active"] == 4
    assert "unavailable" not in body["sessions"]
    assert pool.queries, "the stats route did not query the database"


def test_admin_page_includes_stats_view(tmp_path: Any):
    client = TestClient(create_api_app(_settings(tmp_path)))
    html = client.get("/admin").text

    for marker in (
        'id="view-stats"',
        'id="stats-tiles"',
        'id="stats-journal"',
        "/admin/stats",
        "Nessuna sessione",
        "Nessun backup",
        "non disponibile",
        "textContent",
    ):
        assert marker in html, marker
    assert "innerHTML" not in html
