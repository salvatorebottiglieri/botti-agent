"""Route and collector tests for the admin status surface (#245).

The routes are driven through the real FastAPI app; only auth and the app-state
dict are overridden. ``collect_status`` is exercised directly with fake
subsystems and a recording DB pool so no Postgres or network is touched.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_app_state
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
    return TestClient(app)


ROUTE_HEADERS = {"Authorization": "Bearer dummy-key"}


def test_admin_json_routes_require_bearer_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Any):
    """A missing, malformed or unknown token answers 401 and leaks no data."""
    monkeypatch.setattr("cortex.api.dependencies._app_state", None)
    app = create_api_app(_settings(tmp_path))
    app.dependency_overrides[get_app_state] = lambda: {}
    client = TestClient(app)
    for headers in (
        {},
        {"Authorization": "Bearer not-a-real-token"},
        {"Authorization": "Basic abc"},
    ):
        response = client.get("/admin/status", headers=headers)
        assert response.status_code == 401, (headers, response.text)
        body = response.json()
        assert "subsystems" not in body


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
    """The status route is read-only on Postgres: every statement is a SELECT."""
    from cortex.api.routes import admin_panel

    settings = _settings(tmp_path)
    state = _state(tmp_path, safety_files=True)
    client = _client(state, settings)
    monkeypatch.setattr(admin_panel, "get_settings", lambda: settings)

    response = client.get("/admin/status", headers=ROUTE_HEADERS)
    assert response.status_code == 200, response.text

    pool: FakePool = state["db_pool"]
    assert pool.queries, "the status route did not probe the database"
    for query in pool.queries:
        normalized = " ".join(query.upper().split())
        assert normalized.startswith("SELECT"), query
        assert not any(
            word in normalized
            for word in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE ")
        ), query
