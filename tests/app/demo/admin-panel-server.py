#!/usr/bin/env python3
"""Standalone demo server for the admin panel (#244, phase 6 ui demo).

Runs the REAL FastAPI app (``cortex.api.main.create_api_app(get_settings())``)
under uvicorn with a fake in-memory asyncpg pool, a real EventBus, a real LLM
circuit breaker wrapper and a real tool circuit breaker. No Postgres, MQTT or
LLM network is touched.

The demo script starts this file with ``--port``, ``--state-dir`` and
``--token``. The state directory carries the host config file, the safety
store, the access token file and ``queries.json``: every SQL statement the fake
pool records, rewritten after each query so the demo can assert read-only
SELECTs without adding any production debug endpoint.

Run directly (normally only from tests/app/demo/admin-panel.mjs):

    .venv/bin/python tests/app/demo/admin-panel-server.py \
        --port 8123 --state-dir /tmp/admin-panel-demo --token ctx_demo_token
"""

from __future__ import annotations

import argparse
import asyncio
import atexit
import hashlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

#: Every settings environment name the real process might inherit; cleared so
#: the demo's own environment (and the state `.env`) is the only source.
_SETTINGS_ENV_VARS = (
    "CONFIG_FILE",
    "DATABASE_URL",
    "DB_POOL_MIN_SIZE",
    "DB_POOL_MAX_SIZE",
    "DB_POOL_TIMEOUT",
    "LLM_PROVIDER",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLM_JUDGE_MODEL",
    "LLM_BASE_URL",
    "LLM_EMBEDDING_MODEL",
    "LLM_EMBEDDING_DIMENSIONS",
    "LLM_TIMEOUT",
    "LLM_EXTRA_HEADERS",
    "LLM_PRICING",
    "LLM_CIRCUIT_BREAKER_THRESHOLD",
    "LLM_CIRCUIT_BREAKER_TIMEOUT",
    "LLM_CIRCUIT_BREAKER_HALF_OPEN_SUCCESSES",
    "CIRCUIT_BREAKER_THRESHOLD",
    "CIRCUIT_BREAKER_TIMEOUT",
    "CIRCUIT_BREAKER_HALF_OPEN_SUCCESSES",
    "MQTT_BROKER_URL",
    "MQTT_USERNAME",
    "MQTT_PASSWORD",
    "MQTT_CLIENT_ID_PREFIX",
    "MQTT_KEEPALIVE",
    "MQTT_RECONNECT_INTERVAL",
    "TRACE_SIDECAR_URL",
    "TRACE_SIDECAR_TIMEOUT_S",
    "TRACE_RETENTION_DAYS",
    "APP_HOST",
    "APP_PORT",
    "APP_RELOAD",
    "APP_WORKERS",
    "LOG_LEVEL",
    "LOG_FORMAT",
    "LOG_INCLUDE_TRACE_ID",
    "LEARNING_RESERVOIR_SIZE",
    "LEARNING_SPECTRAL_RADIUS",
    "LEARNING_INPUT_SCALE",
    "LEARNING_LEAK_RATE",
    "LEARNING_RIDGE_LAMBDA",
    "TOOLS_ALLOW",
    "SAFETY_STORE_DIR",
    "SAFETY_BACKUP_RETENTION",
    "SAFETY_BACKUP_ON_MIGRATION",
    "SAFETY_REQUIRE_BACKUP_BEFORE_MIGRATION",
    "SAFETY_SNAPSHOT_ENABLED",
    "SAFETY_SHELL_GUARD",
    "ACCESS_ENABLED",
    "ACCESS_SOCKET",
    "ACCESS_BASE_URL",
    "ACCESS_TOKEN_FILE",
    "ACCESS_TIMEOUT_SECONDS",
    "ACCESS_CONSENT_TTL_SECONDS",
)

CONFIG_TEXT = """# Cortex host configuration — admin panel demo (#244).
# Precedence (ADR-0019): environment > this file > .env > defaults.

database:
  url: "postgresql://cortex:demo-password@localhost:5433/cortex"

llm:
  timeout: 60

trace:
  # Loop events older than this many days are deleted by `cortex traces:cleanup`
  retention_days: 30
"""


# ─── state directory ────────────────────────────────────────────────────────


def prepare_state(state: Path) -> None:
    """Create the state dir artifacts (config, safety store, token, decoys)."""
    (state / "config").mkdir(parents=True, exist_ok=True)
    config_path = state / "config" / "config.yaml"
    config_path.write_text(CONFIG_TEXT, encoding="utf-8")
    # One hour old: the admin readout compares mtime with process start, so
    # restart_required starts false (N-6).
    past = time.time() - 3600
    os.utime(config_path, (past, past))

    safety = state / "safety"
    backups = safety / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    for name in ("cortex-20261225T100000Z.dump", "cortex-20261225T110000Z.dump"):
        (backups / name).write_bytes(f"demo dump: {name}\n".encode())

    snapshot = safety / "snapshots" / "demo-snapshot-1"
    snapshot.mkdir(parents=True, exist_ok=True)
    (snapshot / "original").write_text("original demo bytes\n", encoding="utf-8")

    journal_entries = [
        {
            "id": "demo-1",
            "ts": "2026-12-25T10:00:00+00:00",
            "action": "file_write",
            "targets": ["/tmp/demo.txt"],
            "snapshot": "demo-snapshot-1/original",
            "status": "applied",
        },
        {
            "id": "demo-2",
            "ts": "2026-12-25T10:05:00+00:00",
            "action": "shell",
            "targets": ["rm -rf /tmp/demo"],
            "snapshot": None,
            "status": "denied",
            "reason": "deny-list",
        },
        {
            "id": "demo-3",
            "ts": "2026-12-25T10:10:00+00:00",
            "action": "undo",
            "targets": ["/tmp/demo.txt"],
            "snapshot": "demo-snapshot-1/original",
            "status": "undone",
        },
    ]
    (safety / "journal.jsonl").write_text(
        "".join(json.dumps(entry) + "\n" for entry in journal_entries),
        encoding="utf-8",
    )
    # config-backups/ is intentionally absent until an accepted write lands.

    (state / "access-token").write_text(
        "access-token-demo-not-real\n", encoding="utf-8"
    )
    # Host-only files (ADR-0027): the collector must never open or return them.
    (state / "access-policy.yaml").write_text(
        "policy-secret-sentinel: deny\n", encoding="utf-8"
    )
    (state / "access-audit.jsonl").write_text(
        '{"event": "audit-secret-sentinel"}\n', encoding="utf-8"
    )
    # The readout looks for `.env` in the process cwd: a deterministic dotenv
    # source for the Configuration view badges.
    (state / ".env").write_text("LLM_JUDGE_MODEL=dotenv-judge\n", encoding="utf-8")


def configure_env(state: Path) -> None:
    """Set the demo environment before importing any cortex settings module."""
    for name in _SETTINGS_ENV_VARS:
        os.environ.pop(name, None)
    os.environ["CONFIG_FILE"] = str(state / "config" / "config.yaml")
    os.environ["SAFETY_STORE_DIR"] = str(state / "safety")
    os.environ["LLM_API_KEY"] = "demo-secret-key"
    os.environ["LLM_MODEL"] = "deepseek-v4-flash"
    os.environ["TRACE_SIDECAR_URL"] = "http://127.0.0.1:1"
    os.environ["TRACE_SIDECAR_TIMEOUT_S"] = "0.2"
    os.environ["ACCESS_ENABLED"] = "true"
    os.environ["ACCESS_SOCKET"] = str(state / "missing.sock")
    os.environ["ACCESS_TOKEN_FILE"] = str(state / "access-token")
    os.environ.pop("ACCESS_BASE_URL", None)


# ─── fake asyncpg pool ──────────────────────────────────────────────────────


def _normalize(query: str) -> str:
    return " ".join(query.upper().split())


class FakeConnection:
    """Records every statement and answers the admin SELECTs from fixtures."""

    def __init__(self, pool: FakePool) -> None:
        self._pool = pool

    async def fetchval(self, query: str, *args: Any) -> Any:
        self._pool.record(query)
        if _normalize(query) == "SELECT 1":
            return 1
        return None

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        self._pool.record(query)
        return self._pool.fetchrow_result(query)

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        self._pool.record(query)
        return self._pool.fetch_result(query)

    async def execute(self, query: str, *args: Any) -> str:
        self._pool.record(query)
        return "OK"


class FakePool:
    """In-memory asyncpg-pool stand-in; writes every query to queries.json."""

    def __init__(self, queries_path: Path) -> None:
        self.queries: list[str] = []
        self._queries_path = queries_path
        self._recent_sessions = [
            {
                "id": UUID(int=1000 + index),
                "state": "active" if index < 4 else "ended",
                "last_activity_at": datetime(2026, 12, 25, 10, index, tzinfo=UTC),
            }
            for index in range(12)
        ]
        self._minion_rows = [
            {
                "minion_id": "laptop-1",
                "last_heartbeat_at": datetime(2026, 12, 25, 11, 0, tzinfo=UTC),
            },
            {"minion_id": "phone-1", "last_heartbeat_at": None},
        ]
        self.flush()

    def record(self, query: str) -> None:
        self.queries.append(query)
        self.flush()

    def flush(self) -> None:
        temp = self._queries_path.parent / (self._queries_path.name + ".tmp")
        temp.write_text(json.dumps(self.queries, indent=2), encoding="utf-8")
        os.replace(temp, self._queries_path)

    def fetchrow_result(self, query: str) -> dict[str, Any] | None:
        normalized = _normalize(query)
        if "FROM GOALS" in normalized:
            raise RuntimeError("goals unavailable")
        if "FROM SESSIONS" in normalized:
            return {"total": 12, "active": 4, "ended": 8, "messages": 30}
        if "FROM MINIONS" in normalized:
            return {"total": 2, "online": 1}
        if "FROM BN_CPTS" in normalized:
            return {"cells": 6, "samples": 42}
        if "FROM FACTS" in normalized:
            return {"facts": 10, "concepts": 4, "evidence": 20}
        if "FROM RULE_USES" in normalized:
            return {"uses": 7, "queued_feedback": 2}
        if "FROM LOOP_EVENTS" in normalized:
            return {
                "total": 9,
                "oldest": datetime(2026, 12, 20, 0, 0, tzinfo=UTC),
                "newest": datetime(2026, 12, 25, 0, 0, tzinfo=UTC),
            }
        if "FROM API_KEYS" in normalized:
            if "KEY_HASH" in normalized:
                # Token validation fallback: unknown token must stay 401.
                return None
            return {"total": 5, "active": 4, "revoked": 1}
        return None

    def fetch_result(self, query: str) -> list[dict[str, Any]]:
        normalized = _normalize(query)
        if "FROM GOALS" in normalized:
            raise RuntimeError("goals unavailable")
        if "FROM SESSIONS" in normalized:
            if "ORDER BY" in normalized:
                return self._recent_sessions
            return []
        if "FROM RULES" in normalized:
            return [
                {"state": "staging", "count": 1},
                {"state": "definitive", "count": 2},
            ]
        if "FROM MINIONS" in normalized:
            if "ORDER BY" in normalized:
                return self._minion_rows
            return []
        return []

    def acquire(self) -> _Acquire:
        return _Acquire(self)

    def get_min_size(self) -> int:
        return 2

    def get_max_size(self) -> int:
        return 20

    def get_size(self) -> int:
        return 3


class _Acquire:
    def __init__(self, pool: FakePool) -> None:
        self._pool = pool

    async def __aenter__(self) -> FakeConnection:
        return FakeConnection(self._pool)

    async def __aexit__(self, *exc: Any) -> bool:
        return False


# ─── small stand-ins for the admin subsystems ───────────────────────────────


class _MinionServiceStub:
    def is_connected(self) -> bool:
        return True


class _StubLLM:
    """Minimal client wrapped by the real CircuitBreakerLLMClient (module rules)."""

    async def chat(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("demo LLM stub is offline")

    async def embed(self, text: str) -> list[float]:
        return []

    def get_provider_name(self) -> str:
        return "demo-stub"


class _ToolExecutorStub:
    """Real tool CircuitBreaker + ServiceExecutionMetrics, as the collector reads."""

    def __init__(self) -> None:
        from cortex.services.tool_executor import CircuitBreaker, ServiceExecutionMetrics

        self.circuit_breaker = CircuitBreaker()
        self.metrics = ServiceExecutionMetrics(
            total_calls=4,
            successful_calls=3,
            failed_calls=1,
        )


class _TaskStub:
    def __init__(
        self,
        *,
        done: bool = False,
        cancelled: bool = False,
        exc: BaseException | None = None,
    ) -> None:
        self._done = done
        self._cancelled = cancelled
        self._exc = exc

    def done(self) -> bool:
        return self._done or self._cancelled

    def cancelled(self) -> bool:
        return self._cancelled

    def exception(self) -> BaseException | None:
        return self._exc


async def _prepare_event_bus(bus: Any, base_event: Any) -> None:
    """Start the real bus, subscribe one handler and publish one event."""
    await bus.start()

    async def _handler(event: Any) -> None:
        return None

    await bus.subscribe("demo.event", _handler)
    await bus.publish(
        base_event.create(
            event_type="demo.event",
            payload={"demo": True},
            source_module="demo",
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Admin panel demo server")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args()

    state = Path(args.state_dir).expanduser().resolve()
    state.mkdir(parents=True, exist_ok=True)
    prepare_state(state)
    # Settings modules read the environment and `.env` from the cwd; both are
    # anchored in the state dir (CONFIG_FILE/SAFETY_STORE_DIR are absolute).
    configure_env(state)
    os.chdir(state)

    # Imported only after the environment and cwd are fixed.
    import uvicorn

    import cortex.api.auth as auth
    from cortex.api.dependencies import set_app_state
    from cortex.api.main import create_api_app
    from cortex.config.loader import get_settings
    from cortex.events.base import BaseEvent
    from cortex.events.bus import EventBus
    from cortex.llm.circuit_breaker import CircuitBreaker
    from cortex.llm.wrapper import CircuitBreakerLLMClient

    token_hash = hashlib.sha256(args.token.encode()).hexdigest()
    auth._token_cache.clear()
    auth._token_cache[token_hash] = {"id": "demo-token", "name": "demo"}
    auth._cache_initialized = True

    pool = FakePool(state / "queries.json")
    atexit.register(pool.flush)

    event_bus = EventBus()
    asyncio.run(_prepare_event_bus(event_bus, BaseEvent))

    rule_llm_client = CircuitBreakerLLMClient(_StubLLM(), CircuitBreaker(), "rules")

    app_state: dict[str, Any] = {
        "db_pool": pool,
        "event_bus": event_bus,
        "minion_service": _MinionServiceStub(),
        "llm_client": object(),
        "rule_llm_client": rule_llm_client,
        "tool_executor_service": _ToolExecutorStub(),
        "background_tasks": {
            "evidence_sweep": _TaskStub(),
            "feedback_drain": _TaskStub(),
            "pattern_scan": _TaskStub(done=True, exc=RuntimeError("pattern scan failed")),
            "abduction": _TaskStub(),
        },
        "trace_recorder": object(),
        "evidence_store": object(),
        "pattern_detector": object(),
        "abduction": object(),
        "context_inference": object(),
    }
    set_app_state(app_state)

    app = create_api_app(get_settings())
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
