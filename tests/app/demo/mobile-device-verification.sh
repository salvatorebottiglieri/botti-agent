#!/usr/bin/env bash
# Mobile device verification automation (#254 / #268).
#
# Modes:
#   preflight   run the CI mobile job commands (default)
#   live        HTTP/SSE contract checks against a running Cortex
#   live --fixture  boot the real API app with fakes and run the deterministic matrix
#
# The script prints a paste-ready markdown result block and its exit code is
# the verdict. It never prints the API token.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "${SCRIPT_DIR}/../../.." && pwd)"

usage() {
  cat <<'USAGE'
Usage: tests/app/demo/mobile-device-verification.sh [MODE]

Modes:
  preflight                 (default) Run flutter analyze/test/build apk --release
                            in mobile/, print Flutter/Dart versions, devices,
                            tailnet URL, APK path and sha256.
  live [--base-url URL] [--token TOKEN] [--fixture]
                            Drive the client's HTTP/SSE sequence against a live
                            Cortex (default http://127.0.0.1:8000, or
                            CORTEX_BASE_URL / CORTEX_TOKEN). Goal polling is
                            bounded by CORTEX_GOAL_TIMEOUT_S (default 120 s,
                            capped at 600 s). With --fixture, boot
                            the real FastAPI app with a fake in-memory pool and a
                            scripted execution module on an ephemeral local port
                            and run the deterministic event matrix.
  --help, -h                Show this help.

Exit code 0 only when every check passes. The markdown result block is printed
to stdout and can be pasted into docs/verification/mobile-device-verification.md.
USAGE
}

# ─── preflight ──────────────────────────────────────────────────────────────

ROW_LINES=()
ROW_TOTAL=0
ROW_PASSED=0
ROW_FAILED=0
FAIL_FLAG=0

add_row() {
  local name="$1" status="$2" evidence="${3:-}"
  evidence="${evidence//$'\n'/ }"
  evidence="${evidence//|//}"
  ROW_LINES+=("| ${name} | ${status} | ${evidence} |")
  case "$status" in
    PASS)
      ROW_TOTAL=$((ROW_TOTAL + 1))
      ROW_PASSED=$((ROW_PASSED + 1))
      ;;
    FAIL)
      ROW_TOTAL=$((ROW_TOTAL + 1))
      ROW_FAILED=$((ROW_FAILED + 1))
      FAIL_FLAG=1
      ;;
  esac
}

print_block() {
  local title="$1"
  echo
  echo "### Automated run — ${title} — $(date -u +'%Y-%m-%d %H:%M UTC')"
  echo
  echo "| Check | Result | Evidence |"
  echo "|---|---|---|"
  if [ "${#ROW_LINES[@]}" -gt 0 ]; then
    local line
    for line in "${ROW_LINES[@]}"; do
      echo "$line"
    done
  fi
  echo
  if [ "$FAIL_FLAG" -eq 0 ]; then
    echo "**Verdict:** PASS (${ROW_PASSED}/${ROW_TOTAL} checks passed)"
  else
    echo "**Verdict:** FAIL (${ROW_PASSED}/${ROW_TOTAL} checks passed, ${ROW_FAILED} failed)"
  fi
  echo
}

preflight() {
  ROW_LINES=()
  ROW_TOTAL=0
  ROW_PASSED=0
  ROW_FAILED=0
  FAIL_FLAG=0

  if [ ! -d "$ROOT/mobile" ]; then
    echo "error: mobile/ not found under $ROOT" >&2
    return 2
  fi

  cd "$ROOT/mobile"
  echo "== Mobile device verification: preflight =="

  local version_out="" version_rc=0
  version_out=$(flutter --version 2>&1) || version_rc=$?
  printf '%s\n' "$version_out"
  local flutter_line dart_version
  flutter_line=$(printf '%s\n' "$version_out" | head -n1)
  dart_version=$(printf '%s\n' "$version_out" | grep -oE 'Dart [0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)
  if [ "$version_rc" -eq 0 ] && [ -n "$flutter_line" ]; then
    add_row "flutter --version" PASS "$flutter_line"
  else
    add_row "flutter --version" FAIL "exit ${version_rc}"
  fi
  if [ -n "$dart_version" ]; then
    add_row "Dart version" PASS "$dart_version"
  else
    add_row "Dart version" FAIL "not found in flutter --version output"
  fi

  local devices_out="" devices_rc=0
  devices_out=$(flutter devices 2>&1) || devices_rc=$?
  printf '%s\n' "$devices_out"
  if [ "$devices_rc" -eq 0 ]; then
    add_row "flutter devices" PASS "$(printf '%s\n' "$devices_out" | head -n1)"
  else
    add_row "flutter devices" FAIL "exit ${devices_rc}"
  fi
  if printf '%s\n' "$devices_out" | grep -qi 'android'; then
    echo "Android device attached: yes"
  else
    echo "NOTE: no Android device attached — preflight verifies the build only; the physical pass belongs to the owner."
  fi

  local tailscale_ip="" tailnet_url="unavailable"
  if command -v tailscale >/dev/null 2>&1; then
    tailscale_ip=$(tailscale ip -4 2>/dev/null | head -n1 || true)
  fi
  if [ -n "$tailscale_ip" ]; then
    tailnet_url="http://${tailscale_ip}:8000"
  fi
  echo "Tailnet URL: ${tailnet_url}"

  run_step() {
    local name="$1"
    shift
    local log rc=0
    log=$(mktemp)
    "$@" >"$log" 2>&1 || rc=$?
    if [ "$rc" -eq 0 ]; then
      echo "== ${name}: PASS =="
      tail -n 25 "$log" || true
      add_row "$name" PASS "\$ ${*}; exit 0"
    else
      echo "== ${name}: FAIL (exit ${rc}) =="
      cat "$log" || true
      add_row "$name" FAIL "\$ ${*}; exit ${rc}"
    fi
    rm -f "$log"
  }

  # The CI mobile job commands (pub get included, as in .github/workflows/ci.yml).
  run_step "flutter pub get" flutter pub get
  run_step "flutter analyze" flutter analyze
  run_step "flutter test" flutter test
  run_step "flutter build apk --release" flutter build apk --release

  local apk_rel="build/app/outputs/flutter-apk/app-release.apk"
  local apk_abs="$ROOT/mobile/$apk_rel"
  echo "APK path: $apk_abs"
  if [ -f "$apk_abs" ]; then
    local sha=""
    sha=$(sha256sum "$apk_abs" | awk '{print $1}')
    echo "APK sha256: $sha"
    add_row "APK sha256" PASS "$apk_abs sha256=$sha"
  else
    echo "APK sha256: missing"
    add_row "APK sha256" FAIL "missing $apk_abs"
  fi
  add_row "Tailnet URL" INFO "$tailnet_url"

  print_block "preflight"

  if [ "$FAIL_FLAG" -eq 0 ]; then
    return 0
  fi
  return 1
}

# ─── live / live --fixture ──────────────────────────────────────────────────

resolve_python() {
  if [ -x "$ROOT/.venv/bin/python" ]; then
    PY_CMD=("$ROOT/.venv/bin/python")
  elif command -v uv >/dev/null 2>&1; then
    PY_CMD=(uv run --project "$ROOT" python)
  else
    PY_CMD=(python3)
  fi
}

live() {
  local live_args=()
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --base-url)
        if [ "$#" -lt 2 ]; then
          echo "error: --base-url requires a value" >&2
          exit 2
        fi
        live_args+=(--base-url "$2")
        shift 2
        ;;
      --base-url=*)
        live_args+=(--base-url "${1#*=}")
        shift
        ;;
      --token)
        if [ "$#" -lt 2 ]; then
          echo "error: --token requires a value" >&2
          exit 2
        fi
        live_args+=(--token "$2")
        shift 2
        ;;
      --token=*)
        live_args+=(--token "${1#*=}")
        shift
        ;;
      --fixture)
        live_args+=(--fixture)
        shift
        ;;
      --help|-h)
        usage
        exit 0
        ;;
      *)
        # Never echo the argument: it may be a mistyped token.
        echo "error: unknown argument for live" >&2
        usage >&2
        exit 2
        ;;
    esac
  done

  resolve_python
  export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
  "${PY_CMD[@]}" - "${live_args[@]}" <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx

VALID_EVENTS = (
    "turn",
    "thinking",
    "text",
    "tool_start",
    "tool_done",
    "done",
    "ask_user",
    "consent_requested",
    "error",
)

CHECK_HEALTH = "GET /health (no token) -> 200 components + version"
CHECK_SESSIONS_401 = "GET /sessions?limit=20 (no token) -> 401"
CHECK_SESSIONS_200 = "GET /sessions?limit=20 (with token) -> 200"
CHECK_CREATE_SESSION = "POST /sessions -> id"
CHECK_RESUME = "POST /sessions/{id}/resume -> 200"
CHECK_CHAT_STREAM = "POST /chat/stream -> SSE framing + done fields"
CHECK_GET_SESSION = "GET /sessions/{id}?limit=50 -> 200 messages list"
CHECK_END_SESSION = "POST /sessions/{id}/end -> state ended"
CHECK_GOAL_CREATE = "POST /goals (mobile-verify-) -> id"
CHECK_GOAL_POLL = "GET /goals/{id} poll -> terminal status"
CHECK_RESUME_AFTER_END = "POST /sessions/{id}/resume after end -> 404 (terminal)"

COMMON_CHECKS = [
    CHECK_HEALTH,
    CHECK_SESSIONS_401,
    CHECK_SESSIONS_200,
    CHECK_CREATE_SESSION,
    CHECK_RESUME,
    CHECK_CHAT_STREAM,
    CHECK_GET_SESSION,
    CHECK_END_SESSION,
    CHECK_GOAL_CREATE,
    CHECK_GOAL_POLL,
    CHECK_RESUME_AFTER_END,
]

M_TEXT = "matrix: text turn -> thinking/text then done"
M_TOOL = "matrix: tool turn -> tool_start + tool_done same call id"
M_CONSENT_OPTIONS = "matrix: consent options == CONSENT_OPTIONS"
M_ASK = "matrix: ask_user -> question + options, reply completes turn"
M_ERROR = "matrix: error frame -> session stays usable, retry succeeds"
M_SESSION = "matrix: session end/resume -> ended then resume 404"
M_GOAL = "matrix: goal create + poll -> terminal status"


def consent_answer_check(label: str) -> str:
    return f'matrix: consent answer "{label}"'


def matrix_checks(consent_options: list[str]) -> list[str]:
    """Matrix rows; consent answer rows follow the runtime CONSENT_OPTIONS tuple."""
    return [
        M_TEXT,
        M_TOOL,
        M_CONSENT_OPTIONS,
        *(consent_answer_check(label) for label in consent_options),
        M_ASK,
        M_ERROR,
        M_SESSION,
        M_GOAL,
    ]


DEFAULT_GOAL_TIMEOUT_S = 120.0
MAX_GOAL_TIMEOUT_S = 600.0


def goal_poll_timeout_s() -> float:
    raw = os.environ.get("CORTEX_GOAL_TIMEOUT_S", "").strip()
    if not raw:
        return DEFAULT_GOAL_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_GOAL_TIMEOUT_S
    if value <= 0:
        return DEFAULT_GOAL_TIMEOUT_S
    return min(value, MAX_GOAL_TIMEOUT_S)


TEXT_MSG = "mobile-verify-text turn"
TOOL_MSG = "mobile-verify-tool turn"
CONSENT_REQ_MSG = "mobile-verify-consent request"
ASK_MSG = "mobile-verify-ask user"
ANSWER_MSG = "mobile-verify-answer: Option A"
ERROR_MSG = "mobile-verify-trigger error"
RETRY_MSG = "mobile-verify-retry"
LIVE_MESSAGE = "mobile-verify-reply with the single word ok"


class Results:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []
        self.names: set[str] = set()
        self.ok = True

    def add(self, name: str, ok: bool, evidence: str) -> None:
        ok = bool(ok)
        safe = str(evidence).replace("|", "/").replace("\n", " ")
        self.rows.append((name, ok, safe))
        self.names.add(name)
        if not ok:
            self.ok = False

    def render(self, title: str) -> str:
        lines = [
            f"### Automated run — {title} — {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}",
            "",
            "| Check | Result | Evidence |",
            "|---|---|---|",
        ]
        for name, ok, evidence in self.rows:
            lines.append(f"| {name} | {'PASS' if ok else 'FAIL'} | {evidence} |")
        passed = sum(1 for _, ok, _ in self.rows if ok)
        lines.append("")
        lines.append(
            f"**Verdict:** {'PASS' if self.ok else 'FAIL'} "
            f"({passed}/{len(self.rows)} checks passed)"
        )
        lines.append("")
        return "\n".join(lines)


def parse_args(argv: list[str]) -> tuple[bool, str | None, str | None]:
    fixture = False
    base_url: str | None = None
    token: str | None = None
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--fixture":
            fixture = True
            index += 1
        elif arg == "--base-url":
            base_url = argv[index + 1]
            index += 2
        elif arg == "--token":
            token = argv[index + 1]
            index += 2
        else:
            print("error: unknown live argument", file=sys.stderr)
            raise SystemExit(2)
    return fixture, base_url, token


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        event: str | None = None
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].lstrip())
        if event is None or not data_lines:
            raise ValueError("SSE block missing event or data")
        frames.append((event, json.loads("\n".join(data_lines))))
    return frames


def parse_stream(response: httpx.Response) -> tuple[list[tuple[str, dict[str, Any]]] | None, str | None]:
    if response.status_code != 200:
        return None, f"HTTP {response.status_code}"
    content_type = response.headers.get("content-type", "")
    if not content_type.startswith("text/event-stream"):
        return None, f"content-type={content_type or 'missing'}"
    try:
        frames = parse_sse(response.text)
    except Exception as exc:  # noqa: BLE001 - report, never crash
        return None, f"SSE parse failed: {type(exc).__name__}"
    bad = sorted({event for event, _ in frames if event not in VALID_EVENTS})
    if bad:
        return None, f"invalid event names: {', '.join(bad)}"
    if not frames:
        return None, "empty SSE stream"
    return frames, None


def stream_turn(
    client: httpx.Client, token: str, session_id: str, message: str
) -> tuple[httpx.Response | None, list[tuple[str, dict[str, Any]]] | None, str | None]:
    headers = {"Authorization": f"Bearer {token}"}
    try:
        response = client.post(
            "/chat/stream",
            headers=headers,
            json={"message": message, "session_id": session_id},
            timeout=120.0,
        )
    except Exception as exc:  # noqa: BLE001
        return None, None, f"request failed: {type(exc).__name__}"
    frames, error = parse_stream(response)
    return response, frames, error


def frame_names(frames: list[tuple[str, dict[str, Any]]] | None) -> str:
    if not frames:
        return ""
    return ",".join(event for event, _ in frames)


def first_payload(frames: list[tuple[str, dict[str, Any]]], name: str) -> dict[str, Any] | None:
    for event, payload in frames:
        if event == name:
            return payload
    return None


def last_payload(frames: list[tuple[str, dict[str, Any]]], name: str) -> dict[str, Any] | None:
    for event, payload in reversed(frames):
        if event == name:
            return payload
    return None


def _normalize_query(query: str) -> str:
    return " ".join(query.upper().split())


def start_fixture_server() -> tuple[str, str, list[str], Any, threading.Thread, tempfile.TemporaryDirectory]:
    """Boot the real API app with a fake in-memory pool and scripted execution."""
    settings_env_vars = (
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

    tmpdir = tempfile.TemporaryDirectory(prefix="mobile-verify-fixture-")
    state = Path(tmpdir.name)
    for name in settings_env_vars:
        os.environ.pop(name, None)
    os.environ.pop("CORTEX_TOKEN", None)
    os.environ.pop("CORTEX_BASE_URL", None)
    config_path = state / "config.yaml"
    config_path.write_text("llm:\n  timeout: 30\n", encoding="utf-8")
    os.environ["CONFIG_FILE"] = str(config_path)
    os.environ["LLM_API_KEY"] = "mobile-verify-fixture"
    os.environ["ACCESS_ENABLED"] = "false"
    os.chdir(state)

    import uvicorn

    import cortex.api.auth as auth
    from cortex.api.dependencies import set_app_state
    from cortex.api.main import create_api_app
    from cortex.config.loader import get_settings
    from cortex.execution import ExecutionModule
    from cortex.goals.models import Goal, GoalStatus
    from cortex.interaction.service import InteractionService
    from cortex.sessions.models import Message, MessageRole, Session, SessionState
    from cortex.shared.access import CONSENT_OPTIONS, ConsentDecision, parse_consent_reply
    from cortex.shared.loop_events import (
        AskUserEvent,
        ConsentRequestedEvent,
        ErrorEvent,
        ResponseDoneEvent,
        TextDeltaEvent,
        ThinkingEvent,
        ToolResultEvent,
        ToolStartEvent,
    )

    token = "ctx_" + secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    auth._token_cache.clear()
    auth._token_cache[token_hash] = {"id": "mobile-verify-fixture", "name": "mobile-verify-fixture"}
    auth._cache_initialized = True

    class FakeConnection:
        async def fetchval(self, query: str, *args: Any) -> Any:
            if _normalize_query(query) == "SELECT 1":
                return 1
            return None

        async def fetchrow(self, query: str, *args: Any) -> Any:
            return None

        async def fetch(self, query: str, *args: Any) -> list[Any]:
            return []

        async def execute(self, query: str, *args: Any) -> str:
            return "OK"

    class FakePool:
        def acquire(self) -> Any:
            class _Acquire:
                async def __aenter__(self) -> FakeConnection:
                    return FakeConnection()

                async def __aexit__(self, *exc: Any) -> bool:
                    return False

            return _Acquire()

    class FakeMinionService:
        def is_connected(self) -> bool:
            return True

    class FakeRuleService:
        async def list_active(self) -> list[Any]:
            return []

    class FakeFeedbackQueue:
        async def enqueue(self, item: Any) -> Any:
            return item

        async def list_pending(self, limit: int = 10) -> list[Any]:
            return []

        async def mark_attributed(self, feedback_id: UUID, now: Any) -> None:
            return None

        async def drop_stale(self, cutoff: Any) -> int:
            return 0

    class InMemorySessionRepository:
        def __init__(self) -> None:
            self.sessions: dict[UUID, Session] = {}
            self.messages: dict[UUID, list[Message]] = {}

        async def create(self, trace_enabled: bool = False) -> Session:
            session = Session(trace_enabled=trace_enabled)
            self.sessions[session.id] = session
            self.messages[session.id] = []
            return session

        async def get(self, session_id: UUID) -> Session | None:
            return self.sessions.get(session_id)

        async def update_state(
            self, session_id: UUID, state: Any, ended_at: Any = None
        ) -> Session | None:
            session = self.sessions.get(session_id)
            if session is None:
                return None
            updated = session.model_copy(update={"state": state, "ended_at": ended_at})
            self.sessions[session_id] = updated
            return updated

        async def update_activity(self, session_id: UUID) -> None:
            session = self.sessions.get(session_id)
            if session is not None:
                self.sessions[session_id] = session.model_copy(
                    update={"last_activity_at": datetime.now(UTC)}
                )

        async def add_message(
            self,
            session_id: UUID,
            role: Any,
            content: str,
            tool_calls: list[dict[str, Any]] | None = None,
            tool_call_id: str | None = None,
        ) -> Message:
            message = Message(
                session_id=session_id,
                role=role,
                content=content,
                tool_calls=tool_calls,
                tool_call_id=tool_call_id,
            )
            self.messages.setdefault(session_id, []).append(message)
            await self.update_activity(session_id)
            return message

        async def get_messages(
            self, session_id: UUID, limit: int = 50, before: Any = None
        ) -> list[Message]:
            return list(reversed(self.messages.get(session_id, [])))[:limit]

        async def list_active(self, limit: int = 10) -> list[Session]:
            active = [
                session
                for session in self.sessions.values()
                if session.state != SessionState.ENDED
            ]
            active.sort(key=lambda session: session.last_activity_at, reverse=True)
            return active[:limit]

    class ScriptedExecutionModule(ExecutionModule):
        def __init__(self, repo: InMemorySessionRepository) -> None:
            self.repo = repo
            self.pending_consent: dict[UUID, str] = {}
            self.consent_counter = 0
            self.goals: dict[UUID, Goal] = {}
            self.polls: dict[UUID, int] = {}
            # Inherit start_turn/resume_turn and the TurnBuffer (ADR-0035);
            # this class supplies the scripted stream_chat and goal methods.
            super().__init__(self, None)

        async def _store(self, session_id: UUID, role: Any, content: str) -> None:
            if session_id in self.repo.sessions:
                await self.repo.add_message(session_id, role, content)

        async def stream_chat(
            self,
            session_id: UUID,
            user_message: str,
            *,
            max_iterations: int | None = None,
            stream: bool = False,
            trace_enabled: bool = False,
        ):
            await self._store(session_id, MessageRole.USER, user_message)
            pending_call = self.pending_consent.get(session_id)
            decision = parse_consent_reply(user_message) if pending_call else None
            if pending_call is not None and decision is not None:
                del self.pending_consent[session_id]
                if decision in (ConsentDecision.APPROVE, ConsentDecision.APPROVE_SESSION):
                    events = [
                        ToolStartEvent(
                            session_id=session_id,
                            tool_name="fixture_tool",
                            tool_call_id=pending_call,
                        ),
                        ToolResultEvent(
                            session_id=session_id,
                            tool_name="fixture_tool",
                            tool_call_id=pending_call,
                            success=True,
                            output="fixture output",
                            error=None,
                            execution_time_ms=1.5,
                        ),
                        TextDeltaEvent(
                            session_id=session_id,
                            delta=f"consent outcome: {decision.value}",
                        ),
                        ResponseDoneEvent(
                            session_id=session_id,
                            message=f"consent outcome: {decision.value}",
                            tools_used=["fixture_tool"],
                            iterations=1,
                        ),
                    ]
                else:
                    events = [
                        TextDeltaEvent(
                            session_id=session_id,
                            delta=f"consent outcome: {decision.value}",
                        ),
                        ResponseDoneEvent(
                            session_id=session_id,
                            message=f"consent outcome: {decision.value}",
                            tools_used=[],
                            iterations=0,
                        ),
                    ]
            elif user_message == CONSENT_REQ_MSG:
                self.consent_counter += 1
                call_id = f"call-fixture-consent-{self.consent_counter}"
                self.pending_consent[session_id] = call_id
                question = "Approve fixture_tool for mobile verification?"
                events = [
                    ConsentRequestedEvent(
                        session_id=session_id,
                        tool_name="fixture_tool",
                        tool_call_id=call_id,
                        question=question,
                        options=list(CONSENT_OPTIONS),
                    ),
                    ResponseDoneEvent(
                        session_id=session_id,
                        message=question,
                        tools_used=[],
                        iterations=0,
                    ),
                ]
            elif user_message == TOOL_MSG:
                call_id = "call-fixture-tool-1"
                events = [
                    ThinkingEvent(session_id=session_id, message="Calling the fixture tool."),
                    ToolStartEvent(
                        session_id=session_id,
                        tool_name="fixture_tool",
                        tool_call_id=call_id,
                    ),
                    ToolResultEvent(
                        session_id=session_id,
                        tool_name="fixture_tool",
                        tool_call_id=call_id,
                        success=True,
                        output="fixture output",
                        error=None,
                        execution_time_ms=3.5,
                    ),
                    TextDeltaEvent(session_id=session_id, delta="Tool finished."),
                    ResponseDoneEvent(
                        session_id=session_id,
                        message="Tool finished.",
                        tools_used=["fixture_tool"],
                        iterations=2,
                    ),
                ]
            elif user_message == ASK_MSG:
                question = "Which option do you want?"
                events = [
                    AskUserEvent(
                        session_id=session_id,
                        question=question,
                        options=["Option A", "Option B"],
                    ),
                    ResponseDoneEvent(
                        session_id=session_id,
                        message=question,
                        tools_used=[],
                        iterations=0,
                    ),
                ]
            elif user_message == ANSWER_MSG:
                events = [
                    TextDeltaEvent(session_id=session_id, delta="Answer received."),
                    ResponseDoneEvent(
                        session_id=session_id,
                        message="Answer received.",
                        tools_used=[],
                        iterations=1,
                    ),
                ]
            elif user_message == ERROR_MSG:
                events = [
                    ErrorEvent(
                        session_id=session_id,
                        error="Max iterations exceeded (fixture)",
                        code="max_iterations",
                    )
                ]
            elif user_message == RETRY_MSG:
                events = [
                    TextDeltaEvent(session_id=session_id, delta="Retry succeeded."),
                    ResponseDoneEvent(
                        session_id=session_id,
                        message="Retry succeeded.",
                        tools_used=[],
                        iterations=1,
                    ),
                ]
            else:
                events = [
                    ThinkingEvent(
                        session_id=session_id, message="Thinking about the fixture turn."
                    ),
                    TextDeltaEvent(session_id=session_id, delta="Hello "),
                    TextDeltaEvent(session_id=session_id, delta="from the fixture."),
                    ResponseDoneEvent(
                        session_id=session_id,
                        message="Hello from the fixture.",
                        tools_used=[],
                        iterations=1,
                    ),
                ]

            final_content = ""
            for event in events:
                yield event
                if isinstance(event, ResponseDoneEvent):
                    final_content = event.message
                elif isinstance(event, ErrorEvent):
                    final_content = event.error
            if final_content:
                await self._store(session_id, MessageRole.ASSISTANT, final_content)

        async def create_goal(
            self,
            description: str,
            priority: str = "normal",
            deadline: Any = None,
        ) -> Goal:
            goal = Goal(description=description, priority=priority, status=GoalStatus.RUNNING)
            goal.created_at = time.time()
            goal.started_at = goal.created_at
            self.goals[goal.id] = goal
            return goal

        async def get_goal(self, goal_id: UUID) -> Goal | None:
            goal = self.goals.get(goal_id)
            if goal is None:
                return None
            if goal.status in (GoalStatus.RUNNING, GoalStatus.PENDING):
                self.polls[goal_id] = self.polls.get(goal_id, 0) + 1
                if self.polls[goal_id] >= 2:
                    goal.status = GoalStatus.COMPLETED
                    goal.completed_at = time.time()
            return goal

        async def get_goal_result(self, goal_id: UUID) -> Any:
            return SimpleNamespace(message="fixture goal completed", iterations=2, error=None)

        async def list_active_goals(self) -> list[Goal]:
            return [
                goal
                for goal in self.goals.values()
                if goal.status in (GoalStatus.PENDING, GoalStatus.RUNNING)
            ]

    repo = InMemorySessionRepository()
    execution = ScriptedExecutionModule(repo)
    set_app_state(
        {
            "db_pool": FakePool(),
            "llm_client": object(),
            "minion_service": FakeMinionService(),
            "session_repository": repo,
            "interaction_service": InteractionService(execution, repo),
            "execution_module": execution,
            "rule_service": FakeRuleService(),
            "feedback_queue": FakeFeedbackQueue(),
        }
    )
    app = create_api_app(get_settings())

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="critical",
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if not thread.is_alive():
            tmpdir.cleanup()
            raise RuntimeError("fixture server exited during startup")
        try:
            response = httpx.get(base_url + "/health", timeout=1.0)
            if response.status_code == 200:
                break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.05)
    else:
        server.should_exit = True
        thread.join(timeout=5.0)
        tmpdir.cleanup()
        raise RuntimeError("fixture server did not become healthy")
    return base_url, token, list(CONSENT_OPTIONS), server, thread, tmpdir


def run_checks(
    base_url: str,
    token: str,
    fixture_mode: bool,
    consent_options: list[str],
) -> Results:
    results = Results()
    headers = {"Authorization": f"Bearer {token}"}
    client = httpx.Client(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(120.0, connect=3.0),
        follow_redirects=False,
    )
    sid: str | None = None
    initial_frames: list[tuple[str, dict[str, Any]]] | None = None
    resume_state: Any = None
    end_state: Any = None
    resume_after_status: Any = None
    goal_terminal: str | None = None
    goal_polls = 0
    goal_description = ""
    goal_id: str | None = None

    try:
        # GET /health without token
        try:
            response = client.get("/health", timeout=10.0)
            body = response.json()
            components = body.get("components")
            version = body.get("version")
            ok = (
                response.status_code == 200
                and isinstance(components, dict)
                and len(components) > 0
                and isinstance(version, str)
                and bool(version)
            )
            names = ",".join(components.keys()) if isinstance(components, dict) else "none"
            results.add(
                CHECK_HEALTH,
                ok,
                f"HTTP {response.status_code}; components={names}; version={version}",
            )
        except Exception as exc:  # noqa: BLE001
            results.add(CHECK_HEALTH, False, f"request failed: {type(exc).__name__}")

        # GET /sessions?limit=20 without token -> 401
        try:
            response = client.get("/sessions", params={"limit": 20}, timeout=10.0)
            results.add(CHECK_SESSIONS_401, response.status_code == 401, f"HTTP {response.status_code}")
        except Exception as exc:  # noqa: BLE001
            results.add(CHECK_SESSIONS_401, False, f"request failed: {type(exc).__name__}")

        # GET /sessions?limit=20 with token -> 200
        try:
            response = client.get(
                "/sessions", params={"limit": 20}, headers=headers, timeout=10.0
            )
            body = response.json() if response.status_code == 200 else None
            ok = response.status_code == 200 and isinstance(body, list)
            count = len(body) if isinstance(body, list) else "n/a"
            results.add(
                CHECK_SESSIONS_200,
                ok,
                f"HTTP {response.status_code}; sessions={count}",
            )
        except Exception as exc:  # noqa: BLE001
            results.add(CHECK_SESSIONS_200, False, f"request failed: {type(exc).__name__}")

        # POST /sessions -> id
        try:
            response = client.post("/sessions", headers=headers, json={}, timeout=10.0)
            body = response.json() if response.status_code == 200 else {}
            sid = body.get("id") if isinstance(body, dict) else None
            results.add(
                CHECK_CREATE_SESSION,
                bool(sid),
                f"HTTP {response.status_code}; id={sid if sid else 'none'}",
            )
        except Exception as exc:  # noqa: BLE001
            results.add(CHECK_CREATE_SESSION, False, f"request failed: {type(exc).__name__}")

        if sid:
            # POST /sessions/{id}/resume -> 200
            try:
                response = client.post(
                    f"/sessions/{sid}/resume", headers=headers, timeout=10.0
                )
                body = response.json() if response.status_code == 200 else {}
                resume_state = body.get("state") if isinstance(body, dict) else None
                ok = response.status_code == 200 and bool(resume_state)
                results.add(
                    CHECK_RESUME,
                    ok,
                    f"HTTP {response.status_code}; state={resume_state}",
                )
            except Exception as exc:  # noqa: BLE001
                results.add(CHECK_RESUME, False, f"request failed: {type(exc).__name__}")

            # POST /chat/stream -> SSE framing + done fields
            initial_message = TEXT_MSG if fixture_mode else LIVE_MESSAGE
            _response, initial_frames, error = stream_turn(
                client, token, sid, initial_message
            )
            if initial_frames is None:
                results.add(CHECK_CHAT_STREAM, False, error or "stream failed")
            else:
                done_payload = last_payload(initial_frames, "done")
                done_ok = (
                    done_payload is not None
                    and all(
                        field in done_payload
                        for field in ("final_message", "tool_calls", "iterations")
                    )
                    and "message" not in done_payload
                    and "tools_used" not in done_payload
                )
                results.add(
                    CHECK_CHAT_STREAM,
                    done_ok,
                    f"HTTP 200; frames={frame_names(initial_frames)}; "
                    f"done_fields=final_message,tool_calls,iterations; "
                    f"iterations={done_payload.get('iterations') if done_payload else 'n/a'}",
                )

            if fixture_mode:
                from cortex.shared.access import parse_consent_reply

                # Matrix: text turn (the common turn above is the text turn)
                text_frames = initial_frames or []
                text_names = frame_names(text_frames)
                text_ok = (
                    bool(text_frames)
                    and any(event == "thinking" for event, _ in text_frames)
                    and any(event == "text" for event, _ in text_frames)
                    and text_frames[-1][0] == "done"
                )
                results.add(
                    M_TEXT,
                    text_ok,
                    f"frames={text_names}; done_fields=final_message,tool_calls,iterations",
                )

                # Matrix: tool turn -> tool_start + tool_done same call id
                _response, tool_frames, error = stream_turn(client, token, sid, TOOL_MSG)
                if tool_frames is None:
                    results.add(M_TOOL, False, error or "stream failed")
                else:
                    starts = [data for event, data in tool_frames if event == "tool_start"]
                    dones = [data for event, data in tool_frames if event == "tool_done"]
                    paired = bool(
                        starts
                        and dones
                        and starts[0].get("tool_call_id") == dones[0].get("tool_call_id")
                        and starts[0].get("tool_name") == dones[0].get("tool_name")
                    )
                    tool_name = starts[0].get("tool_name") if starts else "none"
                    call_id = starts[0].get("tool_call_id") if starts else "none"
                    ok = paired and any(event == "done" for event, _ in tool_frames)
                    results.add(
                        M_TOOL,
                        ok,
                        f"tool={tool_name}; call_id={call_id}; paired={paired}",
                    )

                # Matrix: consent options and every runtime CONSENT_OPTIONS label in separate turns
                all_options_ok = True
                first_options: list[str] | None = None
                for label in consent_options:
                    row_name = consent_answer_check(label)
                    expected = parse_consent_reply(label)
                    expected_decision = expected.value if expected is not None else "unknown"
                    _response, request_frames, error = stream_turn(
                        client, token, sid, CONSENT_REQ_MSG
                    )
                    if request_frames is None:
                        results.add(row_name, False, error or "consent request failed")
                        all_options_ok = False
                        continue
                    consent_payload = first_payload(request_frames, "consent_requested")
                    options = consent_payload.get("options") if consent_payload else None
                    call_id = consent_payload.get("tool_call_id") if consent_payload else None
                    if first_options is None:
                        first_options = options
                    if options != consent_options:
                        all_options_ok = False

                    _response, answer_frames, error = stream_turn(client, token, sid, label)
                    if answer_frames is None:
                        results.add(row_name, False, error or "consent answer failed")
                        continue
                    start_count = sum(1 for event, _ in answer_frames if event == "tool_start")
                    done_count = sum(1 for event, _ in answer_frames if event == "tool_done")
                    done_payload = last_payload(answer_frames, "done") or {}
                    final_message = str(done_payload.get("final_message", ""))
                    if final_message.startswith("consent outcome: "):
                        decision = final_message.removeprefix("consent outcome: ").strip()
                    else:
                        decision = "unknown"
                    if expected_decision == "deny":
                        ok = (
                            decision == expected_decision
                            and start_count == 0
                            and done_count == 0
                        )
                    else:
                        tool_ids_ok = bool(call_id) and all(
                            data.get("tool_call_id") == call_id
                            for event, data in answer_frames
                            if event in ("tool_start", "tool_done")
                        )
                        ok = (
                            decision == expected_decision
                            and start_count == 1
                            and done_count == 1
                            and tool_ids_ok
                        )
                    results.add(
                        row_name,
                        ok,
                        f"decision={decision}; tool_start={start_count}; tool_done={done_count}",
                    )
                options_text = " + ".join(str(item) for item in (first_options or []))
                options_ok = all_options_ok and first_options == consent_options
                results.add(
                    M_CONSENT_OPTIONS,
                    options_ok,
                    f"options={options_text}; equals CONSENT_OPTIONS={options_ok}",
                )

                # Matrix: ask_user + reply completes a turn
                _response, ask_frames, error = stream_turn(client, token, sid, ASK_MSG)
                if ask_frames is None:
                    results.add(M_ASK, False, error or "ask_user stream failed")
                else:
                    ask_payload = first_payload(ask_frames, "ask_user")
                    question = ask_payload.get("question") if ask_payload else None
                    options = ask_payload.get("options") if ask_payload else None
                    _response, reply_frames, error = stream_turn(
                        client, token, sid, ANSWER_MSG
                    )
                    reply_done = bool(
                        reply_frames
                        and any(event == "done" for event, _ in reply_frames)
                        and not any(event == "ask_user" for event, _ in reply_frames)
                        and not any(event == "error" for event, _ in reply_frames)
                    )
                    ok = bool(
                        ask_payload
                        and question
                        and isinstance(options, list)
                        and len(options) > 0
                        and reply_done
                    )
                    results.add(
                        M_ASK,
                        ok,
                        f"question={question}; options="
                        + " + ".join(str(item) for item in (options or []))
                        + f"; reply_done={reply_done}",
                    )

                # Matrix: error frame keeps the session usable; retry succeeds
                _response, error_frames, error = stream_turn(
                    client, token, sid, ERROR_MSG
                )
                error_payload = (
                    first_payload(error_frames, "error") if error_frames else None
                )
                error_code = error_payload.get("code") if error_payload else None
                _response, retry_frames, error = stream_turn(client, token, sid, RETRY_MSG)
                retry_done = bool(
                    retry_frames
                    and any(event == "done" for event, _ in retry_frames)
                    and not any(event == "error" for event, _ in retry_frames)
                )
                ok = bool(error_payload and error_code == "max_iterations" and retry_done)
                results.add(
                    M_ERROR,
                    ok,
                    f"error_code={error_code}; retry_done={retry_done}; same_session=True",
                )

            # GET /sessions/{id}?limit=50 -> messages list
            try:
                response = client.get(
                    f"/sessions/{sid}",
                    params={"limit": 50},
                    headers=headers,
                    timeout=10.0,
                )
                body = response.json() if response.status_code == 200 else {}
                messages = body.get("messages") if isinstance(body, dict) else None
                ok = response.status_code == 200 and isinstance(messages, list)
                count = len(messages) if isinstance(messages, list) else "n/a"
                results.add(
                    CHECK_GET_SESSION,
                    ok,
                    f"HTTP {response.status_code}; messages={count}",
                )
            except Exception as exc:  # noqa: BLE001
                results.add(CHECK_GET_SESSION, False, f"request failed: {type(exc).__name__}")

            # POST /sessions/{id}/end -> state ended
            try:
                response = client.post(
                    f"/sessions/{sid}/end", headers=headers, timeout=10.0
                )
                body = response.json() if response.status_code == 200 else {}
                end_state = body.get("state") if isinstance(body, dict) else None
                ok = response.status_code == 200 and end_state == "ended"
                results.add(
                    CHECK_END_SESSION,
                    ok,
                    f"HTTP {response.status_code}; state={end_state}",
                )
            except Exception as exc:  # noqa: BLE001
                results.add(CHECK_END_SESSION, False, f"request failed: {type(exc).__name__}")

            # POST /goals with mobile-verify- description -> id
            kind = "fixture" if fixture_mode else "live"
            goal_description = f"mobile-verify-{kind}-{int(time.time())}"
            try:
                response = client.post(
                    "/goals",
                    headers=headers,
                    json={"description": goal_description, "priority": "normal"},
                    timeout=30.0,
                )
                body = response.json() if response.status_code == 200 else {}
                goal_id = body.get("id") if isinstance(body, dict) else None
                ok = (
                    response.status_code == 200
                    and bool(goal_id)
                    and goal_description.startswith("mobile-verify-")
                )
                results.add(
                    CHECK_GOAL_CREATE,
                    ok,
                    f"HTTP {response.status_code}; id={goal_id if goal_id else 'none'}; "
                    f"description={goal_description}",
                )
            except Exception as exc:  # noqa: BLE001
                results.add(CHECK_GOAL_CREATE, False, f"request failed: {type(exc).__name__}")

            # Poll GET /goals/{id} to terminal status
            if goal_id:
                last_status = "unknown"
                deadline = time.monotonic() + goal_poll_timeout_s()
                try:
                    while time.monotonic() < deadline:
                        goal_polls += 1
                        response = client.get(
                            f"/goals/{goal_id}", headers=headers, timeout=30.0
                        )
                        if response.status_code != 200:
                            last_status = f"http_{response.status_code}"
                            time.sleep(0.2)
                            continue
                        body = response.json()
                        if isinstance(body, dict) and "goal_id" in body:
                            goal_terminal = "completed" if body.get("success") else "failed"
                            break
                        last_status = (
                            body.get("status", "unknown")
                            if isinstance(body, dict)
                            else "unknown"
                        )
                        if last_status in ("completed", "failed"):
                            goal_terminal = last_status
                            break
                        time.sleep(0.2)
                except Exception as exc:  # noqa: BLE001
                    last_status = f"error:{type(exc).__name__}"
                ok = goal_terminal in ("completed", "failed")
                results.add(
                    CHECK_GOAL_POLL,
                    ok,
                    f"terminal={goal_terminal}; polls={goal_polls}; last_status={last_status}",
                )
            else:
                results.add(CHECK_GOAL_POLL, False, "no goal id")

            # POST /sessions/{id}/resume after end -> 404 (terminal)
            try:
                response = client.post(
                    f"/sessions/{sid}/resume", headers=headers, timeout=10.0
                )
                resume_after_status = response.status_code
                results.add(
                    CHECK_RESUME_AFTER_END,
                    response.status_code == 404,
                    f"HTTP {response.status_code}; state=ended",
                )
            except Exception as exc:  # noqa: BLE001
                results.add(
                    CHECK_RESUME_AFTER_END, False, f"request failed: {type(exc).__name__}"
                )

            if fixture_mode:
                session_ok = (
                    resume_state == "active"
                    and end_state == "ended"
                    and resume_after_status == 404
                )
                results.add(
                    M_SESSION,
                    session_ok,
                    f"resume_200={resume_state == 'active'}; "
                    f"end_state={end_state}; resume_after_end={resume_after_status}",
                )
                goal_ok = (
                    goal_terminal in ("completed", "failed")
                    and bool(goal_id)
                    and goal_description.startswith("mobile-verify-")
                )
                results.add(
                    M_GOAL,
                    goal_ok,
                    f"terminal={goal_terminal}; polls={goal_polls}; "
                    f"description_prefix={'mobile-verify-' if goal_description.startswith('mobile-verify-') else 'wrong'}",
                )
    finally:
        client.close()

    expected = list(COMMON_CHECKS) + (
        matrix_checks(consent_options) if fixture_mode else []
    )
    for name in expected:
        if name not in results.names:
            results.add(name, False, "not run: prerequisite failed")
    return results


def main(argv: list[str]) -> int:
    fixture, base_url_arg, token_arg = parse_args(argv)
    token = token_arg or os.environ.get("CORTEX_TOKEN") or ""
    base_url = (
        base_url_arg
        or os.environ.get("CORTEX_BASE_URL")
        or "http://127.0.0.1:8000"
    ).rstrip("/")

    fixture_state: tuple[Any, threading.Thread, tempfile.TemporaryDirectory] | None = None
    consent_options: list[str] = []
    try:
        if fixture:
            base_url, token, consent_options, server, thread, tmpdir = start_fixture_server()
            fixture_state = (server, thread, tmpdir)
        try:
            results = run_checks(base_url, token, fixture, consent_options)
        except Exception as exc:  # noqa: BLE001
            results = Results()
            message = str(exc)
            if token:
                message = message.replace(token, "<redacted>")
            results.add("live runner", False, f"unexpected error: {type(exc).__name__}: {message}")
            expected = list(COMMON_CHECKS) + (
                matrix_checks(consent_options) if fixture else []
            )
            for name in expected:
                if name not in results.names:
                    results.add(name, False, "not run: runner error")
    except Exception as exc:  # noqa: BLE001
        results = Results()
        message = str(exc)
        if token:
            message = message.replace(token, "<redacted>")
        results.add("live runner", False, f"startup error: {type(exc).__name__}: {message}")
    finally:
        if fixture_state is not None:
            server, thread, tmpdir = fixture_state
            try:
                server.should_exit = True
                thread.join(timeout=10.0)
            finally:
                tmpdir.cleanup()

    title = "live --fixture" if fixture else "live"
    print(results.render(f"{title} ({base_url})"))
    return 0 if results.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
PY
}

# ─── dispatch ───────────────────────────────────────────────────────────────

if [ "$#" -eq 0 ]; then
  if preflight; then exit 0; else exit 1; fi
fi

case "$1" in
  preflight)
    shift
    if [ "$#" -ne 0 ]; then
      echo "error: preflight takes no arguments" >&2
      usage >&2
      exit 2
    fi
    if preflight; then exit 0; else exit 1; fi
    ;;
  live)
    shift
    live "$@"
    ;;
  --help|-h)
    usage
    exit 0
    ;;
  *)
    echo "error: unknown mode" >&2
    usage >&2
    exit 2
    ;;
esac
