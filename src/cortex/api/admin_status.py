"""Per-subsystem status collectors for the admin panel (#245).

Each collector is wrapped by :func:`collect_status` so one failure degrades only
its own subsystem entry: the response stays 200 and the rest of the page loads.
Reads are SELECT-only on Postgres and never touch the host-access policy or
audit files (ADR-0027).
"""

from __future__ import annotations

import copy
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from cortex.config.models import Settings
from cortex.safety import SafetyStore

_TASK_NAMES = ("evidence_sweep", "feedback_drain", "pattern_scan", "abduction")

_DEFAULT_DETAILS: dict[str, dict[str, Any]] = {
    "database": {"pool_min": None, "pool_max": None, "pool_size": None},
    "event_bus": {"running": False, "subscriptions": 0, "published": 0},
    "mqtt": {"connected": False},
    "minions": {"total": 0, "online": 0, "offline": 0},
    "llm": {"provider": "", "model": "", "api_key_configured": False},
    "circuit_breakers": {
        "llm": [],
        "tools": {"state": "unknown", "failure_count": 0, "metrics": {}},
    },
    "background_tasks": {name: "unknown" for name in _TASK_NAMES},
    "trace_sidecar": {"url": ""},
    "host_access": {
        "enabled": False,
        "socket": False,
        "token_file": False,
        "reachable": None,
    },
    "safety_store": {"readable": False, "backups": 0, "journal_entries": 0},
}


def _error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


def _failed_entry(name: str, exc: Exception) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "status": "unhealthy",
        "detail": {**copy.deepcopy(_DEFAULT_DETAILS[name]), "error": _error(exc)},
    }
    if name == "database":
        entry["latency_ms"] = None
    return entry


async def _safe_async(
    name: str, probe: Callable[[], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    try:
        return await probe()
    except Exception as exc:  # a failing collector is isolated to its own entry
        return _failed_entry(name, exc)


def _safe_sync(name: str, probe: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return probe()
    except Exception as exc:  # a failing collector is isolated to its own entry
        return _failed_entry(name, exc)


async def _probe_http(
    url: str, *, timeout: float, socket_path: str | None = None
) -> int:
    """GET a health URL over TCP or a Unix socket; returns the status code."""
    transport: httpx.AsyncBaseTransport | None = None
    if socket_path is not None:
        transport = httpx.AsyncHTTPTransport(uds=socket_path)
    async with httpx.AsyncClient(
        transport=transport, timeout=max(0.05, float(timeout))
    ) as client:
        response = await client.get(url)
        return response.status_code


def _pool_sizes(pool: Any) -> dict[str, int | None]:
    def read(method_name: str) -> int | None:
        method = getattr(pool, method_name, None)
        if not callable(method):
            return None
        try:
            value = method()
        except Exception:
            return None
        return value if isinstance(value, int) else None

    return {
        "pool_min": read("get_min_size"),
        "pool_max": read("get_max_size"),
        "pool_size": read("get_size"),
    }


async def _collect_database(state: Mapping[str, Any]) -> dict[str, Any]:
    pool = state.get("db_pool")
    if pool is None:
        return {
            "status": "unknown",
            "latency_ms": None,
            "detail": {
                **_DEFAULT_DETAILS["database"],
                "error": "database pool not available",
            },
        }

    start = time.perf_counter()
    try:
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
    except Exception as exc:
        return {
            "status": "unhealthy",
            "latency_ms": round((time.perf_counter() - start) * 1000, 3),
            "detail": {**_pool_sizes(pool), "error": _error(exc)},
        }

    return {
        "status": "healthy",
        "latency_ms": round((time.perf_counter() - start) * 1000, 3),
        "detail": _pool_sizes(pool),
    }


def _collect_event_bus(state: Mapping[str, Any]) -> dict[str, Any]:
    bus = state.get("event_bus")
    if bus is None:
        return {
            "status": "unknown",
            "detail": {
                **_DEFAULT_DETAILS["event_bus"],
                "error": "event bus not available",
            },
        }

    status = bus.status()
    running = bool(status.get("running"))
    detail = {
        "running": running,
        "subscriptions": int(status.get("subscriptions", 0)),
        "published": int(status.get("published", 0)),
    }
    return {"status": "healthy" if running else "unhealthy", "detail": detail}


def _collect_mqtt(state: Mapping[str, Any]) -> dict[str, Any]:
    service = state.get("minion_service")
    if service is None:
        return {
            "status": "unknown",
            "detail": {**_DEFAULT_DETAILS["mqtt"], "error": "minion service not available"},
        }

    connected = bool(service.is_connected())
    return {
        "status": "healthy" if connected else "unhealthy",
        "detail": {"connected": connected},
    }


async def _collect_minions(state: Mapping[str, Any]) -> dict[str, Any]:
    pool = state.get("db_pool")
    if pool is None:
        return {
            "status": "unknown",
            "detail": {
                **_DEFAULT_DETAILS["minions"],
                "error": "database pool not available",
            },
        }

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT COUNT(*) AS total, COUNT(last_heartbeat_at) AS online FROM minions"
        )
    total = int(row["total"] or 0) if row is not None else 0
    online = int(row["online"] or 0) if row is not None else 0
    return {
        "status": "healthy",
        "detail": {"total": total, "online": online, "offline": max(total - online, 0)},
    }


def _collect_llm(settings: Settings) -> dict[str, Any]:
    configured = bool(settings.llm.api_key.get_secret_value())
    return {
        "status": "healthy" if configured else "unhealthy",
        "detail": {
            "provider": settings.llm.provider,
            "model": settings.llm.model,
            "api_key_configured": configured,
        },
    }


def _collect_circuit_breakers(state: Mapping[str, Any]) -> dict[str, Any]:
    llm_breakers: list[dict[str, Any]] = []
    seen: set[int] = set()
    for key in sorted(state):
        if key != "llm_client" and not key.endswith("_llm_client"):
            continue
        client = state.get(key)
        if client is None or id(client) in seen:
            continue
        seen.add(id(client))
        method = getattr(client, "breaker_status", None)
        if not callable(method):
            continue
        status = method()
        if not isinstance(status, dict):
            continue
        llm_breakers.append(
            {
                "module": str(status.get("module", "")),
                "state": str(status.get("state", "unknown")),
                "retry_after_s": status.get("retry_after_s"),
            }
        )

    executor = state.get("tool_executor_service")
    tools: dict[str, Any] = copy.deepcopy(_DEFAULT_DETAILS["circuit_breakers"]["tools"])
    has_breakers = bool(llm_breakers)
    if executor is not None:
        breaker = executor.circuit_breaker
        metrics = executor.metrics
        breaker_state = breaker.state
        state_value = (
            breaker_state.value
            if hasattr(breaker_state, "value")
            else str(breaker_state)
        )
        tools = {
            "state": str(state_value),
            "failure_count": int(breaker.failure_count),
            "metrics": {
                "total_calls": int(metrics.total_calls),
                "successful_calls": int(metrics.successful_calls),
                "failed_calls": int(metrics.failed_calls),
                "rejected_calls": int(metrics.rejected_calls),
                "circuit_open_rejections": int(metrics.circuit_open_rejections),
                "success_rate": float(metrics.success_rate),
            },
        }
        has_breakers = True

    if not has_breakers:
        return {
            "status": "unknown",
            "detail": {"llm": llm_breakers, "tools": tools},
        }
    any_open = any(entry["state"] == "open" for entry in llm_breakers) or (
        tools["state"] == "open"
    )
    return {
        "status": "unhealthy" if any_open else "healthy",
        "detail": {"llm": llm_breakers, "tools": tools},
    }


def _task_state(task: Any) -> str:
    if task is None:
        return "unknown"
    if task.cancelled():
        return "cancelled"
    if task.done():
        return "failed" if task.exception() is not None else "done"
    return "running"


def _collect_background_tasks(state: Mapping[str, Any]) -> dict[str, Any]:
    tasks = state.get("background_tasks")
    if not isinstance(tasks, Mapping):
        return {
            "status": "unknown",
            "detail": dict(_DEFAULT_DETAILS["background_tasks"]),
        }

    detail = {name: _task_state(tasks.get(name)) for name in _TASK_NAMES}
    states = set(detail.values())
    if states & {"failed", "cancelled"}:
        status = "unhealthy"
    elif states == {"unknown"}:
        status = "unknown"
    else:
        status = "healthy"
    return {"status": status, "detail": detail}


async def _collect_trace_sidecar(settings: Settings) -> dict[str, Any]:
    url = settings.trace.sidecar_url.rstrip("/")
    timeout = min(float(settings.trace.sidecar_timeout_s), 2.0)
    detail: dict[str, Any] = {"url": url}
    try:
        status_code = await _probe_http(f"{url}/health", timeout=timeout)
    except Exception as exc:
        detail["error"] = _error(exc)
        return {"status": "unhealthy", "detail": detail}
    if 200 <= status_code < 300:
        return {"status": "healthy", "detail": detail}
    detail["status_code"] = status_code
    return {"status": "unhealthy", "detail": detail}


def _exists(path: str) -> bool:
    try:
        return bool(path) and Path(path).exists()
    except OSError:
        return False


def _is_file(path: str) -> bool:
    try:
        return bool(path) and Path(path).is_file()
    except OSError:
        return False


async def _collect_host_access(settings: Settings) -> dict[str, Any]:
    access = settings.access
    detail: dict[str, Any] = {
        "enabled": bool(access.enabled),
        "socket": _exists(access.socket),
        "token_file": _is_file(access.token_file),
        "reachable": None,
    }
    if not access.enabled:
        return {"status": "unknown", "detail": detail}

    socket_path: str | None = None
    if access.base_url:
        url = f"{access.base_url.rstrip('/')}/v1/health"
    else:
        url = "http://sidecar/v1/health"
        socket_path = access.socket
    timeout = min(float(access.timeout_seconds), 2.0)
    try:
        status_code = await _probe_http(url, timeout=timeout, socket_path=socket_path)
    except Exception:
        detail["reachable"] = False
        return {"status": "unhealthy", "detail": detail}

    reachable = 200 <= status_code < 300
    detail["reachable"] = reachable
    return {"status": "healthy" if reachable else "unhealthy", "detail": detail}


def _collect_safety_store(settings: Settings) -> dict[str, Any]:
    store_dir = Path(settings.safety.store_dir)
    try:
        readable = store_dir.is_dir() and os.access(store_dir, os.R_OK | os.X_OK)
    except OSError:
        readable = False

    if not readable:
        return {
            "status": "unhealthy",
            "detail": {
                "readable": False,
                "backups": 0,
                "journal_entries": 0,
                "error": "safety store not readable",
            },
        }

    try:
        backups_dir = store_dir / "backups"
        backups = sum(1 for _ in backups_dir.glob("*.dump")) if backups_dir.is_dir() else 0
        journal_entries = len(SafetyStore(settings.safety).entries())
    except Exception as exc:
        return {
            "status": "unhealthy",
            "detail": {
                "readable": False,
                "backups": 0,
                "journal_entries": 0,
                "error": _error(exc),
            },
        }

    return {
        "status": "healthy",
        "detail": {
            "readable": True,
            "backups": backups,
            "journal_entries": journal_entries,
        },
    }


async def collect_status(
    state: Mapping[str, Any], settings: Settings, *, process_started_at: float
) -> dict[str, Any]:
    """Collect every subsystem's status, isolating each probe's failure."""
    subsystems: dict[str, dict[str, Any]] = {
        "database": await _safe_async("database", lambda: _collect_database(state)),
        "event_bus": _safe_sync("event_bus", lambda: _collect_event_bus(state)),
        "mqtt": _safe_sync("mqtt", lambda: _collect_mqtt(state)),
        "minions": await _safe_async("minions", lambda: _collect_minions(state)),
        "llm": _safe_sync("llm", lambda: _collect_llm(settings)),
        "circuit_breakers": _safe_sync(
            "circuit_breakers", lambda: _collect_circuit_breakers(state)
        ),
        "background_tasks": _safe_sync(
            "background_tasks", lambda: _collect_background_tasks(state)
        ),
        "trace_sidecar": await _safe_async(
            "trace_sidecar", lambda: _collect_trace_sidecar(settings)
        ),
        "host_access": await _safe_async(
            "host_access", lambda: _collect_host_access(settings)
        ),
        "safety_store": _safe_sync(
            "safety_store", lambda: _collect_safety_store(settings)
        ),
    }
    unhealthy = any(entry.get("status") == "unhealthy" for entry in subsystems.values())
    return {
        "status": "unhealthy" if unhealthy else "healthy",
        "version": settings.version,
        "timestamp": datetime.now(UTC).isoformat(),
        "subsystems": subsystems,
    }
