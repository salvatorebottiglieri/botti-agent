#!/usr/bin/env python3
"""Demo script for mobile notifications (#249, tickets #258-#262).

Exercises the feature through its public surfaces — the Python notification
module, the HTTP routes, the execution/agent loops, the shipped migrations and
the Dart app suite through named Flutter test witnesses — and asserts every one
of the 29 acceptance criteria (AC-1..AC-29) in ticket order.

Run:

    .venv/bin/python tests/app/demo/mobile-notifications.py --out transcript.txt

Exit 0 only when every step asserts; the first failure prints
``FAIL <step>: <error>`` and exits 1. All Cortex imports are lazy so the same
script can be pointed at the pre-feature base tree with ``--root`` and fail
cleanly on the first missing capability.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

DEFAULT_ROOT = Path(__file__).resolve().parents[3]
EM_DASH = "\u2014"
AUTH_HEADERS = {"Authorization": "Bearer demo-token"}

GOAL_ID = "11111111-1111-1111-1111-111111111111"
SESSION_ID = "22222222-2222-2222-2222-222222222222"
CONSENT_QUESTION = "Approve shell? rm -rf /tmp/x is outside the policy"

# ─── invariant witnesses (pinned by traceability) ──────────────────────────

INVARIANT_NODEIDS: dict[str, list[str]] = {
    "N-1": [
        "tests/unit/test_notifications.py::TestNotificationForEvent::test_consent_payload_has_no_answer_fields",
        "tests/unit/test_mobile_notifications.py::test_dart_consent_flow_has_no_notification_actions",
    ],
    "N-2": [
        "tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_returns_the_gate_record_and_server_options",
        "tests/unit/test_mobile_notifications.py::test_dart_consent_options_equal_python_source",
    ],
    "N-3": [
        "tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_route_truth",
    ],
    "N-4": [
        "tests/unit/test_notifications.py::TestNotificationPublisher::test_publisher_dedupes_by_key",
        "tests/unit/test_mobile_notifications.py::test_dart_payload_key_templates_match_python_keys",
    ],
    "N-5": [
        "tests/unit/test_notifications.py::TestNotificationPublisher::test_handler_schedules_and_returns_before_the_post_completes",
        "tests/unit/test_notifications.py::TestNotificationPublisher::test_unreachable_endpoint_is_logged_and_not_raised",
    ],
    "N-6": [
        "tests/unit/execution/test_module.py::TestExecutionModuleTerminalEvents::test_a_goal_publishes_one_terminal_event",
    ],
    "N-7": [
        "tests/unit/agentic/test_loop_consent.py::TestConsentRequestedEvent::test_consent_halt_publishes_consent_requested_once",
    ],
    "N-8": [
        "tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_subscription_routes_require_bearer_token",
        "tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_non_http_endpoint_is_rejected",
        "tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_upsert_by_endpoint_is_idempotent",
    ],
    "N-9": [
        "tests/unit/test_mobile_notifications.py::test_dart_notification_center_suppresses_while_resumed",
    ],
    "N-10": [
        "tests/unit/test_notifications.py::test_schema_adds_only_push_subscriptions",
    ],
    "N-11": [
        "tests/unit/test_notifications.py::TestNotificationForEvent::test_wire_payload_is_facts_not_rendered_text",
        "tests/unit/test_mobile_notifications.py::test_dart_wire_kind_constants_equal_python_source",
    ],
    "N-12": [
        "tests/unit/test_main_wiring.py::test_agent_loop_gets_the_consent_gate_when_access_is_enabled",
    ],
    "N-13..N-19": [
        "tests/unit/test_notifications.py::test_push_subscriptions_is_owned_by_notifications_module",
        "tests/unit/test_mobile_notifications.py::test_no_container_module_imports_notifications_internals",
        "tests/unit/test_mobile_notifications.py::test_notifications_module_imports_only_events_and_db",
        "tests/unit/test_module_boundaries.py::test_the_shared_kernel_imports_no_module",
        "tests/unit/test_module_doors.py::test_each_door_lists_what_it_publishes",
    ],
}

LOCAL_NOTIFICATION_WITNESSES = [
    "a backgrounded turn entering complete raises exactly one notification",
    "a backgrounded turn failing raises one notification with the error",
    "a backgrounded consent halt raises one notification with the question",
    "a backgrounded ask_user halt keeps the turn key",
    "resumed suppresses local notifications: the screen is the notification",
    "onTurnEnded composes a sensible default body for every status",
    "a polled goal reaching terminal raises one notification only while backgrounded",
    "the terminal notification fires only on the non-terminal -> terminal transition",
    "reopening an already-terminal goal never notifies, even when backgrounded",
    "a goal polled to terminal while resumed does not notify",
    "onGoalTerminal composes the failed body and skips non-terminal goals",
    "the same key twice shows one notification",
]

PAIRING_WITNESSES = [
    "the endpoint is registered and its id stored; failures degrade to unregistered",
    "a failed registration never throws and records not registered",
    "a rotated endpoint re-registers and replaces the stored id",
    "a failed removal of the old endpoint still registers and stores the new id",
    "unregister removes the stored subscription, clears it and stops the registrar",
    "a failed removal still clears the store and never throws",
    "pairing registers this device endpoint and stores the returned id",
    "a rotated endpoint re-registers and keeps one row per endpoint",
    "Unpair removes the subscription and clears the stored id",
    "a failed removal never blocks unpair",
]

DESIGN_SYSTEM_WITNESSES = [
    "body text clears 4.5:1 on canvas and surface",
    "the accent reads on its own tint",
    "spacing steps ascend",
    "radii ascend and the pill is round",
    "type sizes descend",
    "motion durations ascend, and breathing is the slowest",
    "the touch target is Material's minimum",
    "no widget file carries a raw construction number",
    "the scanner is able to fail",
]

CONSENT_OPTIONS_WITNESSES = [
    "the Python module is where the consent parser lives",
    "the app offers exactly CONSENT_OPTIONS, in order",
    "every option parses back as a decision, so no label is dead weight",
    "the answers are not prettified for the UI",
]

REQUIRED_DEMO_FILES = [
    "src/cortex/notifications/publisher.py",
    "src/cortex/api/routes/notifications.py",
    "migrations/013_push_subscriptions.sql",
    "mobile/test/notifications_test.dart",
    "mobile/test/notifications_payload_test.dart",
    "mobile/test/notifications_background_test.dart",
]


# ─── transcript and small helpers ──────────────────────────────────────────


class Transcript:
    """Tees every printed line to stdout and, optionally, to ``--out``."""

    def __init__(self, out_path: Path | None) -> None:
        self._file = None
        if out_path is not None:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            self._file = out_path.open("w", encoding="utf-8")

    def emit(self, text: str = "") -> None:
        print(text, flush=True)
        if self._file is not None:
            self._file.write(text + "\n")
            self._file.flush()

    def emit_block(self, text: str, prefix: str = "  ") -> None:
        for line in text.splitlines():
            self.emit(prefix + line)

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


class _RecordingBus:
    """A publish-only event-bus double that records the BaseEvents it sees."""

    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)


def _recording_transport(
    *, status_code: int = 204, error: Exception | None = None, gate: Any = None
) -> Any:
    import httpx

    class RecordingTransport(httpx.AsyncBaseTransport):
        def __init__(self) -> None:
            self.requests: list[httpx.Request] = []
            self.started = asyncio.Event()
            self.completed = asyncio.Event()

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            self.started.set()
            if gate is not None:
                await gate.wait()
            if error is not None:
                raise error
            self.completed.set()
            return httpx.Response(status_code, request=request)

    return RecordingTransport()


def _loop_builder() -> Any:
    from cortex.agentic.models import Context

    class Builder:
        max_messages = 20

        async def build(self, session_id: Any, user_message: str, mode: Any, **_: Any) -> Context:
            return Context(session_id=session_id)

    return Builder()


def _fake_session_repo() -> MagicMock:
    repo = MagicMock()
    repo.add_message = AsyncMock(return_value=MagicMock())
    repo.get_messages = AsyncMock(return_value=[])
    return repo


def _consent_tool_result(call: Any, question: str) -> Any:
    from cortex.shared.access import CONSENT_CONTROL
    from cortex.tools import ToolResult

    return ToolResult(
        tool_call_id=call.id,
        tool_name=call.name,
        success=False,
        error="outside the policy",
        control=CONSENT_CONTROL,
        metadata={"call_id": call.id, "tool_name": call.name, "question": question},
    )


def _make_loop(
    *,
    reasoner: Any,
    executor: Any,
    event_bus: Any,
    consent_gate: Any = None,
    session_repository: Any = None,
) -> Any:
    from cortex.agentic.loop import AgentLoop

    return AgentLoop(
        context_builder=_loop_builder(),
        reasoner=reasoner,
        executor=executor,
        event_bus=event_bus,
        session_repository=session_repository,
        consent_gate=consent_gate,
    )


def _run_goal(
    description: str, *, fail_with: Exception | None = None
) -> tuple[Any, Any, list[Any]]:
    """Drive create_goal + run_goal through ExecutionModule and return its events."""
    from cortex.agentic.models import GoalResult
    from cortex.execution.module import ExecutionModule
    from cortex.goals import InMemoryGoalRepository

    class FakeLoop:
        async def run_goal(
            self, goal_id: UUID, description: str, max_iterations: int | None = None
        ) -> GoalResult:
            if fail_with is not None:
                raise fail_with
            return GoalResult(
                goal_id=goal_id,
                success=True,
                message="All done",
                iterations=3,
            )

    async def scenario() -> tuple[Any, Any, list[Any]]:
        bus = _RecordingBus()
        module = ExecutionModule(
            agent_loop=FakeLoop(),
            event_bus=bus,
            goal_repository=InMemoryGoalRepository(),
        )
        goal = await module.create_goal(description=description)
        # create_goal also schedules a background run; cancel it so this demo
        # drives the single run synchronously and observes exactly one event.
        pending = list(getattr(module, "_goal_tasks", ()))
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        result = await module.run_goal(goal.id, description)
        return goal, result, bus.events

    return asyncio.run(scenario())


def _build_api_apps(repository: Any, gate: Any) -> tuple[Any, Any]:
    """The notification + session routers with authenticated and open clients."""
    from fastapi import FastAPI

    from cortex.api.auth import get_api_key
    from cortex.api.dependencies import set_app_state
    from cortex.api.routes import notifications, sessions

    set_app_state({"push_subscriptions": repository, "consent_gate": gate})

    def make(authenticate: bool) -> FastAPI:
        app = FastAPI()
        app.include_router(notifications.router)
        app.include_router(sessions.router)
        if authenticate:
            app.dependency_overrides[get_api_key] = lambda: "test-hash"
        return app

    return make(True), make(False)


# ─── the demo ──────────────────────────────────────────────────────────────


class Demo:
    def __init__(self, root: Path, transcript: Transcript) -> None:
        self.root = root
        self.transcript = transcript
        self._pytest_cache: dict[tuple[str, ...], tuple[int, str]] = {}
        self._flutter_tests_cache: tuple[int, str] | None = None
        self._flutter_analyze_cache: tuple[int, str] | None = None
        self._mobile_lib_text_cache: str | None = None
        self._mobile_lib_paths: dict[str, str] | None = None

    # ── execution shell ────────────────────────────────────────────────────

    def run(self) -> int:
        steps: list[tuple[int, str, Callable[[], None]]] = [
            (1, "subscription routes: bearer auth, endpoint validation, upsert identity, delete 204", self.ac1),
            (2, "terminal goal events carry description; publisher POSTs once per endpoint and dedupes keys", self.ac2),
            (3, "handler returns before I/O; endpoint errors logged not raised; empty registry makes no call", self.ac3),
            (4, "migration adds only push_subscriptions; no notification/outbox/delivery row persisted", self.ac4),
            (5, "lint-imports and module boundary/door tests green with the new notifications module", self.ac5),
            (6, "demo flow: register endpoint, goal finishes POSTs goal_terminal, delete stops POSTs", self.ac6),
            (7, "invariants pinned: N-4, N-5, N-6, N-8, N-10, N-11, N-13..N-19", self.ac7),
            (8, "consent halt publishes consent.requested once with four fields; normal/goal emit none", self.ac8),
            (9, "consent_pending payload has no answer/action; once per endpoint per key", self.ac9),
            (10, "pending-consent: 401, 200 gate record + CONSENT_OPTIONS, 404 none/expired/disabled, read-only", self.ac10),
            (11, "production gate wiring and a consent label resolves the pending", self.ac11),
            (12, "invariants pinned: N-1, N-2, N-3, N-7, N-12", self.ac12),
            (13, "backgrounded turn complete/fail/halt raises one key-id notification; resumed none", self.ac13),
            (14, "polled goal terminal notifies only backgrounded non-terminal -> terminal transition", self.ac14),
            (15, "rationale before OS dialog, Not now/denied keep app working, Status state and settings", self.ac15),
            (16, "same key replaces with same notification id; tapping opens session or goal", self.ac16),
            (17, "local-notification paths tested via fakes; flutter analyze and design-system tests green", self.ac17),
            (18, "invariants pinned: N-4 (app), N-9", self.ac18),
            (19, "pairing registers id, Unpair removes, rotation replaces one row, failures non-blocking", self.ac19),
            (20, "closed-app goal wake via UnifiedPush/ntfy shows Goal completed/failed; tap opens goal", self.ac20),
            (21, "same stream/push key shows one notification; unknown payload kinds ignored", self.ac21),
            (22, "Dart contract test pins wire kinds/fields against the Python source", self.ac22),
            (23, "flutter analyze/test green; mobile-app spec and ADR-0032 updated", self.ac23),
            (24, "invariants pinned: N-4, N-11", self.ac24),
            (25, "closed-app consent request shows one Consent needed notification, no actions; tap opens Chat", self.ac25),
            (26, "reopened session loading -> frozen card; 404/error -> stored question, no card", self.ac26),
            (27, "consent labels send the exact label as next message and mark the card answered", self.ac27),
            (28, "consent copy/layout matches product-review mockup; design-system and contract tests green", self.ac28),
            (29, "invariants pinned: N-1 (app), N-2 (app)", self.ac29),
        ]
        for number, description, fn in steps:
            self.transcript.emit(f"AC-{number} {EM_DASH} {description}")
            try:
                fn()
            except Exception as exc:
                self.transcript.emit(f"FAIL AC-{number}: {type(exc).__name__}: {exc}")
                return 1
            self.transcript.emit("OK")
        return 0

    # ── shared gates on the tree under test ────────────────────────────────

    def _require_feature_files(self, paths: list[str]) -> None:
        missing = [p for p in paths if not (self.root / p).is_file()]
        assert not missing, f"feature files missing under {self.root}: {missing}"

    def _run_pytest(self, nodeids: list[str], label: str) -> None:
        unique = list(dict.fromkeys(nodeids))
        key = tuple(unique)
        if key not in self._pytest_cache:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", *unique],
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=600,
            )
            output = (proc.stdout or "") + (proc.stderr or "")
            self._pytest_cache[key] = (proc.returncode, output)
            self.transcript.emit(f"  $ pytest -q ({label})")
            self.transcript.emit_block(output.rstrip())
        code, output = self._pytest_cache[key]
        assert code == 0, (
            f"pytest failed (rc={code}) for {label}: {output.strip()[-800:]}"
        )

    def _invariant_nodeids(self, names: list[str]) -> list[str]:
        nodeids: list[str] = []
        for name in names:
            assert name in INVARIANT_NODEIDS, f"unknown invariant {name}"
            nodeids.extend(INVARIANT_NODEIDS[name])
        return nodeids

    def _flutter_binary(self) -> str:
        found = shutil.which("flutter")
        if found:
            return found
        fallback = Path("/mnt/muletto/workspace/.local/flutter/bin/flutter")
        assert fallback.is_file(), "flutter binary not found on PATH or fallback"
        return str(fallback)

    def _flutter_tests(self) -> str:
        if self._flutter_tests_cache is None:
            cmd = [
                self._flutter_binary(),
                "test",
                "--concurrency=1",
                "--reporter",
                "expanded",
                "test/notifications_test.dart",
                "test/notifications_payload_test.dart",
                "test/notifications_background_test.dart",
                "test/design_system_test.dart",
                "test/consent_options_test.dart",
            ]
            self.transcript.emit("  $ " + " ".join(cmd[1:]))
            proc = subprocess.run(
                cmd,
                cwd=self.root / "mobile",
                capture_output=True,
                text=True,
                timeout=900,
            )
            output = (proc.stdout or "") + (proc.stderr or "")
            self._flutter_tests_cache = (proc.returncode, output)
            self.transcript.emit_block(output.rstrip())
        code, output = self._flutter_tests_cache
        assert code == 0, f"flutter test failed (rc={code}): {output.strip()[-1200:]}"
        assert "All tests passed!" in output, "flutter test did not report All tests passed!"
        return output

    def _flutter_analyze(self) -> str:
        if self._flutter_analyze_cache is None:
            cmd = [self._flutter_binary(), "analyze"]
            self.transcript.emit("  $ flutter analyze")
            proc = subprocess.run(
                cmd,
                cwd=self.root / "mobile",
                capture_output=True,
                text=True,
                timeout=600,
            )
            output = (proc.stdout or "") + (proc.stderr or "")
            self._flutter_analyze_cache = (proc.returncode, output)
            self.transcript.emit_block(output.rstrip())
        code, output = self._flutter_analyze_cache
        assert code == 0, f"flutter analyze failed (rc={code}): {output.strip()[-800:]}"
        assert "No issues found" in output, "flutter analyze did not report no issues"
        return output

    def _assert_dart_witnesses(self, output: str, titles: list[str]) -> None:
        displayed: list[str] = []
        for line in output.splitlines():
            match = re.match(
                r"^\d+:\d+ \+\d+(?: ~\d+)?(?: -\d+)?: (.*)$", line
            )
            if match:
                displayed.append(match.group(1))
        missing = [title for title in titles if not any(title in line for line in displayed)]
        assert not missing, f"Dart witnesses not shown as passed: {missing}"

    def _mobile_lib(self) -> str:
        if self._mobile_lib_text_cache is None:
            lib = self.root / "mobile" / "lib"
            assert lib.is_dir(), f"missing {lib}"
            self._mobile_lib_text_cache = "\n".join(
                path.read_text(encoding="utf-8")
                for path in sorted(lib.rglob("*.dart"))
            )
        return self._mobile_lib_text_cache

    def _mobile_lib_files(self) -> dict[str, str]:
        if self._mobile_lib_paths is None:
            lib = self.root / "mobile" / "lib"
            self._mobile_lib_paths = {
                path.relative_to(lib).as_posix(): path.read_text(encoding="utf-8")
                for path in sorted(lib.rglob("*.dart"))
            }
        return self._mobile_lib_paths

    # ── Python steps: AC-1 .. AC-12 ────────────────────────────────────────

    def ac1(self) -> None:
        from fastapi.testclient import TestClient

        from cortex.notifications import InMemoryPushSubscriptionRepository

        self._require_feature_files(
            ["src/cortex/notifications/repository.py", "src/cortex/api/routes/notifications.py"]
        )
        repository = InMemoryPushSubscriptionRepository()
        auth_app, open_app = _build_api_apps(repository, gate=None)

        with TestClient(auth_app) as client, TestClient(open_app) as unauth:
            endpoint = "https://ntfy.example/alice"

            # Bearer is required on both subscription writes.
            assert (
                unauth.post(
                    "/notifications/subscriptions", json={"endpoint": endpoint}
                ).status_code
                == 401
            )
            assert (
                unauth.post(
                    "/notifications/subscriptions",
                    headers={"Authorization": "Bearer wrong-token"},
                    json={"endpoint": endpoint},
                ).status_code
                == 401
            )
            assert unauth.delete(f"/notifications/subscriptions/{uuid4()}").status_code == 401
            assert (
                unauth.delete(
                    f"/notifications/subscriptions/{uuid4()}",
                    headers={"Authorization": "Bearer wrong-token"},
                ).status_code
                == 401
            )

            # Non-http(s), malformed and over-long endpoints are 422.
            bad_endpoints = [
                "",
                "not-a-url",
                "/relative/topic",
                "ftp://ntfy.example/alice",
                "http://",
                "https://ntfy.example/topic with space",
                "https://ntfy.example/topic\nnewline",
                "https://ntfy.example/" + "a" * 2100,
            ]
            for bad in bad_endpoints:
                response = client.post(
                    "/notifications/subscriptions",
                    headers=AUTH_HEADERS,
                    json={"endpoint": bad},
                )
                assert response.status_code == 422, (
                    f"{bad!r}: {response.status_code} {response.text}"
                )
            assert asyncio.run(repository.list_all()) == []

            # A valid endpoint registers one row with the exact response fields.
            first = client.post(
                "/notifications/subscriptions",
                headers=AUTH_HEADERS,
                json={"endpoint": endpoint, "device_label": "Pixel"},
            )
            assert first.status_code == 200, first.text
            body = first.json()
            assert set(body) == {"id", "endpoint", "device_label", "created_at", "updated_at"}
            assert body["endpoint"] == endpoint
            assert body["device_label"] == "Pixel"
            UUID(body["id"])

            # Upsert by endpoint returns the same id and keeps the stored label.
            second = client.post(
                "/notifications/subscriptions",
                headers=AUTH_HEADERS,
                json={"endpoint": endpoint},
            )
            assert second.status_code == 200, second.text
            assert second.json()["id"] == body["id"]
            assert second.json()["device_label"] == "Pixel"
            rows = asyncio.run(repository.list_all())
            assert [row.endpoint for row in rows] == [endpoint]

            # DELETE returns 204 for an existing id and for an unknown id.
            deleted = client.delete(
                f"/notifications/subscriptions/{body['id']}", headers=AUTH_HEADERS
            )
            assert deleted.status_code == 204
            assert deleted.content == b""
            assert asyncio.run(repository.list_all()) == []

            unknown = client.delete(
                f"/notifications/subscriptions/{uuid4()}", headers=AUTH_HEADERS
            )
            assert unknown.status_code == 204
            assert unknown.content == b""

    def ac2(self) -> None:
        import httpx

        from cortex.notifications import InMemoryPushSubscriptionRepository, NotificationPublisher

        completed_goal, completed_result, completed_events = _run_goal("Ship the feature")
        assert completed_result.success is True
        completed_terminal = [
            event
            for event in completed_events
            if event.type in ("goal.completed", "goal.failed")
        ]
        assert [event.type for event in completed_terminal] == ["goal.completed"], [
            event.type for event in completed_events
        ]
        completed_payload = completed_terminal[0].payload
        assert completed_payload["goal_id"] == str(completed_goal.id)
        assert completed_payload["description"] == "Ship the feature"
        assert completed_payload["message"] == "All done"

        failed_goal, failed_result, failed_events = _run_goal(
            "Break things", fail_with=RuntimeError("kaboom")
        )
        assert failed_result.success is False
        failed_terminal = [
            event
            for event in failed_events
            if event.type in ("goal.completed", "goal.failed")
        ]
        assert [event.type for event in failed_terminal] == ["goal.failed"], [
            event.type for event in failed_events
        ]
        failed_payload = failed_terminal[0].payload
        assert failed_payload["goal_id"] == str(failed_goal.id)
        assert failed_payload["description"] == "Break things"
        assert failed_payload["error"] == "kaboom"

        async def scenario() -> None:
            repository = InMemoryPushSubscriptionRepository()
            await repository.upsert("https://ntfy.example/one")
            await repository.upsert("https://ntfy.example/two")
            transport = _recording_transport(status_code=204)
            client = httpx.AsyncClient(transport=transport)
            publisher = NotificationPublisher(repository, client=client)
            try:
                await publisher.handle_event(completed_terminal[0])
                await publisher.idle()
                assert len(transport.requests) == 2
                expected_completed = {
                    "kind": "goal_terminal",
                    "goal_id": str(completed_goal.id),
                    "status": "completed",
                    "description": "Ship the feature",
                    "message": "All done",
                    "error": None,
                }
                for request in transport.requests:
                    assert request.method == "POST"
                    assert request.headers["content-type"] == "application/json"
                    assert json.loads(request.content) == expected_completed
                assert sorted(str(request.url) for request in transport.requests) == [
                    "https://ntfy.example/one",
                    "https://ntfy.example/two",
                ]

                await publisher.handle_event(failed_terminal[0])
                await publisher.idle()
                assert len(transport.requests) == 4
                failed_requests = transport.requests[2:]
                expected_failed = {
                    "kind": "goal_terminal",
                    "goal_id": str(failed_goal.id),
                    "status": "failed",
                    "description": "Break things",
                    "message": None,
                    "error": "kaboom",
                }
                for request in failed_requests:
                    assert json.loads(request.content) == expected_failed
                assert sorted(str(request.url) for request in failed_requests) == [
                    "https://ntfy.example/one",
                    "https://ntfy.example/two",
                ]

                # A repeated key dedupes: no further POST for either event.
                before = len(transport.requests)
                await publisher.handle_event(completed_terminal[0])
                await publisher.handle_event(failed_terminal[0])
                await publisher.idle()
                assert len(transport.requests) == before
            finally:
                await client.aclose()

        asyncio.run(scenario())

    def ac3(self) -> None:
        import httpx

        from cortex.events.base import BaseEvent
        from cortex.notifications import InMemoryPushSubscriptionRepository, NotificationPublisher

        payload = {
            "goal_id": GOAL_ID,
            "description": "Ship the feature",
            "message": "All done",
            "iterations": 3,
            "timestamp": 1234.5,
        }
        event = BaseEvent.create(
            event_type="goal.completed", payload=payload, source_module="demo"
        )

        class Capture(logging.Handler):
            def __init__(self) -> None:
                super().__init__()
                self.messages: list[str] = []

            def emit(self, record: logging.LogRecord) -> None:
                self.messages.append(record.getMessage())

        async def scenario() -> None:
            logger = logging.getLogger("cortex.notifications.publisher")
            old_level = logger.level
            logger.setLevel(logging.WARNING)
            capture = Capture()
            logger.addHandler(capture)
            try:
                # 1. handle_event returns before the network POST completes.
                repository = InMemoryPushSubscriptionRepository()
                await repository.upsert("https://ntfy.example/alice")
                gate = asyncio.Event()
                transport = _recording_transport(gate=gate)
                client = httpx.AsyncClient(transport=transport)
                publisher = NotificationPublisher(repository, client=client)
                try:
                    await asyncio.wait_for(publisher.handle_event(event), timeout=0.5)
                    await asyncio.wait_for(transport.started.wait(), timeout=0.5)
                    assert transport.completed.is_set() is False
                    gate.set()
                    await publisher.idle()
                    assert transport.completed.is_set() is True
                finally:
                    await client.aclose()

                # 2. An unreachable endpoint is logged and never raised.
                unreachable_repo = InMemoryPushSubscriptionRepository()
                await unreachable_repo.upsert("https://ntfy.example/down")
                error = httpx.ConnectError("connection refused")
                error_transport = _recording_transport(error=error)
                error_client = httpx.AsyncClient(transport=error_transport)
                error_publisher = NotificationPublisher(
                    unreachable_repo, client=error_client
                )
                try:
                    capture.messages.clear()
                    await error_publisher.handle_event(event)
                    await error_publisher.idle()
                    assert len(error_transport.requests) == 1
                    assert any(
                        "connection refused" in message for message in capture.messages
                    ), capture.messages
                finally:
                    await error_client.aclose()

                # 3. An empty registry makes no call.
                empty_repo = InMemoryPushSubscriptionRepository()
                empty_transport = _recording_transport()
                empty_client = httpx.AsyncClient(transport=empty_transport)
                empty_publisher = NotificationPublisher(empty_repo, client=empty_client)
                try:
                    await empty_publisher.handle_event(event)
                    await empty_publisher.idle()
                    assert empty_transport.requests == []
                finally:
                    await empty_client.aclose()
            finally:
                logger.removeHandler(capture)
                logger.setLevel(old_level)

        asyncio.run(scenario())

    def ac4(self) -> None:
        migration_path = self.root / "migrations" / "013_push_subscriptions.sql"
        assert migration_path.is_file(), f"missing {migration_path}"
        migration_text = migration_path.read_text(encoding="utf-8")
        table_def = re.compile(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)",
            re.IGNORECASE,
        )
        migration_tables = [m.group(1) for m in table_def.finditer(migration_text)]
        assert migration_tables == ["push_subscriptions"], migration_tables
        assert "CREATE TABLE IF NOT EXISTS push_subscriptions" in migration_text
        assert "CHECK (length(endpoint) <= 2048 AND endpoint ~* '^https?://')" in migration_text
        assert "CHECK (device_label IS NULL OR length(device_label) <= 120)" in migration_text

        # No notification, outbox or delivery table exists in any migration.
        all_tables: set[str] = set()
        for path in sorted((self.root / "migrations").glob("*.sql")):
            all_tables |= {m.group(1) for m in table_def.finditer(path.read_text(encoding="utf-8"))}
        assert "push_subscriptions" in all_tables
        forbidden_tables = [
            table
            for table in sorted(all_tables)
            if any(part in table.lower() for part in ("notification", "outbox", "delivery"))
        ]
        assert forbidden_tables == [], forbidden_tables

        # Only the notifications repository queries the table.
        source_root = self.root / "src" / "cortex"
        access = re.compile(
            r"\b(?:FROM|INTO|UPDATE|TABLE|JOIN)\s+push_subscriptions\b", re.IGNORECASE
        )
        owners = [
            path.relative_to(source_root).as_posix()
            for path in sorted(source_root.rglob("*.py"))
            if access.search(path.read_text(encoding="utf-8"))
        ]
        assert owners == ["notifications/repository.py"], owners

    def ac5(self) -> None:
        self._require_feature_files(
            [
                "src/cortex/notifications/__init__.py",
                "src/cortex/notifications/repository.py",
                "src/cortex/notifications/publisher.py",
            ]
        )
        lint_imports = Path(sys.executable).with_name("lint-imports")
        if lint_imports.is_file():
            command = [str(lint_imports)]
        else:
            found = shutil.which("lint-imports")
            assert found, "lint-imports binary not found beside python or on PATH"
            command = [found]
        proc = subprocess.run(
            command,
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=300,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        self.transcript.emit("  $ lint-imports")
        self.transcript.emit_block(output.rstrip())
        assert proc.returncode == 0, f"lint-imports failed (rc={proc.returncode})"
        assert "0 broken" in output, output[-600:]
        assert "notifications internals are private to notifications KEPT" in output, (
            "the notifications module contract is missing or broken"
        )
        self._run_pytest(
            [
                "tests/unit/test_module_boundaries.py",
                "tests/unit/test_module_doors.py",
            ],
            "AC-5 boundaries and doors",
        )

    def ac6(self) -> None:
        import httpx

        from cortex.notifications import InMemoryPushSubscriptionRepository, NotificationPublisher

        endpoint = "https://ntfy.example/pixel"
        repository = InMemoryPushSubscriptionRepository()
        subscription = asyncio.run(repository.upsert(endpoint, "Pixel"))

        goal, result, events = _run_goal("Ship the feature")
        assert result.success is True
        terminal = [e for e in events if e.type == "goal.completed"]
        assert len(terminal) == 1, [e.type for e in events]
        assert terminal[0].payload["description"] == "Ship the feature"

        async def publish_one(event: Any) -> tuple[list[Any], dict[str, Any]]:
            transport = _recording_transport(status_code=204)
            client = httpx.AsyncClient(transport=transport)
            publisher = NotificationPublisher(repository, client=client)
            try:
                await publisher.handle_event(event)
                await publisher.idle()
            finally:
                await client.aclose()
            bodies = [json.loads(request.content) for request in transport.requests]
            return transport.requests, bodies[0] if bodies else {}

        requests, body = asyncio.run(publish_one(terminal[0]))
        assert len(requests) == 1
        assert str(requests[0].url) == endpoint
        assert body == {
            "kind": "goal_terminal",
            "goal_id": str(goal.id),
            "status": "completed",
            "description": "Ship the feature",
            "message": "All done",
            "error": None,
        }

        # Delete the subscription and run another goal: no further POST.
        assert asyncio.run(repository.remove(subscription.id)) is True
        assert asyncio.run(repository.list_all()) == []
        _, _, next_events = _run_goal("Ship the feature again")
        next_terminal = [e for e in next_events if e.type == "goal.completed"]
        assert len(next_terminal) == 1
        next_requests, next_body = asyncio.run(publish_one(next_terminal[0]))
        assert next_requests == [], next_body

    def ac7(self) -> None:
        self._require_feature_files(REQUIRED_DEMO_FILES)
        nodeids = self._invariant_nodeids(
            ["N-4", "N-5", "N-6", "N-8", "N-10", "N-11", "N-13..N-19"]
        )
        self._run_pytest(nodeids, "AC-7 invariants N-4..N-19")

    def ac8(self) -> None:
        from cortex.agentic.models import Decision
        from cortex.shared.loop_events import ConsentRequestedEvent
        from cortex.tools import ToolCall

        async def scenario() -> None:
            # A consent halt publishes consent.requested exactly once.
            session_id = uuid4()
            call = ToolCall(id="call_1", name="shell", arguments={"command": "rm -rf /tmp/x"})
            reasoner = MagicMock()
            reasoner.reason = AsyncMock(return_value=Decision.execute_tools([call]))
            executor = MagicMock()
            executor.execute_single = AsyncMock(
                return_value=_consent_tool_result(call, CONSENT_QUESTION)
            )
            bus = _RecordingBus()
            loop = _make_loop(
                reasoner=reasoner,
                executor=executor,
                event_bus=bus,
                session_repository=_fake_session_repo(),
            )
            events = [event async for event in loop.stream_chat(session_id, "delete it")]

            consent = [event for event in bus.events if event.type == "consent.requested"]
            assert len(consent) == 1, [event.type for event in bus.events]
            assert consent[0].payload == {
                "session_id": str(session_id),
                "tool_name": "shell",
                "tool_call_id": "call_1",
                "question": CONSENT_QUESTION,
            }
            assert any(isinstance(event, ConsentRequestedEvent) for event in events)

            # A normal respond turn publishes no consent.requested.
            normal_bus = _RecordingBus()
            normal_reasoner = MagicMock()
            normal_reasoner.reason = AsyncMock(return_value=Decision.respond("Hello!"))
            normal_loop = _make_loop(
                reasoner=normal_reasoner,
                executor=MagicMock(),
                event_bus=normal_bus,
                session_repository=_fake_session_repo(),
            )
            _ = [event async for event in normal_loop.stream_chat(uuid4(), "hi")]
            assert [
                event.type for event in normal_bus.events if event.type == "consent.requested"
            ] == []

            # A goal run publishes no consent.requested (nor terminal goal events).
            goal_bus = _RecordingBus()
            goal_reasoner = MagicMock()
            goal_reasoner.reason = AsyncMock(return_value=Decision.respond("Done"))
            goal_loop = _make_loop(
                reasoner=goal_reasoner,
                executor=MagicMock(),
                event_bus=goal_bus,
            )
            await goal_loop.run_goal(uuid4(), "Task")
            goal_types = [event.type for event in goal_bus.events]
            assert "consent.requested" not in goal_types, goal_types
            assert "goal.completed" not in goal_types and "goal.failed" not in goal_types

        asyncio.run(scenario())

    def ac9(self) -> None:
        import httpx

        from cortex.events.base import BaseEvent
        from cortex.notifications import (
            InMemoryPushSubscriptionRepository,
            NotificationKind,
            NotificationPublisher,
            notification_for_event,
        )

        payload = {
            "session_id": SESSION_ID,
            "tool_name": "shell",
            "tool_call_id": "call_1",
            "question": CONSENT_QUESTION,
        }
        notification = notification_for_event("consent.requested", payload)
        assert notification is not None
        assert notification.kind is NotificationKind.CONSENT_PENDING
        assert notification.key == f"consent:{SESSION_ID}:call_1"
        wire = notification.to_wire()
        assert wire == {
            "kind": "consent_pending",
            "session_id": SESSION_ID,
            "tool_name": "shell",
            "tool_call_id": "call_1",
            "question": CONSENT_QUESTION,
        }
        for forbidden in ("answer", "option", "options", "action", "decision", "approve", "deny"):
            assert forbidden not in wire, f"{forbidden!r} must not travel in the payload"

        event = BaseEvent.create(
            event_type="consent.requested", payload=payload, source_module="demo"
        )

        async def scenario() -> None:
            repository = InMemoryPushSubscriptionRepository()
            await repository.upsert("https://ntfy.example/one")
            await repository.upsert("https://ntfy.example/two")
            transport = _recording_transport(status_code=204)
            client = httpx.AsyncClient(transport=transport)
            publisher = NotificationPublisher(repository, client=client)
            try:
                await publisher.handle_event(event)
                await publisher.handle_event(event)
                await publisher.idle()
                assert len(transport.requests) == 2
                assert sorted(str(request.url) for request in transport.requests) == [
                    "https://ntfy.example/one",
                    "https://ntfy.example/two",
                ]
                for request in transport.requests:
                    body = json.loads(request.content)
                    assert body == wire
                    assert set(body) == {
                        "kind",
                        "session_id",
                        "tool_name",
                        "tool_call_id",
                        "question",
                    }
            finally:
                await client.aclose()

        asyncio.run(scenario())

    def ac10(self) -> None:
        from fastapi.testclient import TestClient

        from cortex.notifications import InMemoryPushSubscriptionRepository
        from cortex.shared.access import CONSENT_OPTIONS
        from cortex.tools import PendingConsent, ToolCall

        class FakeGate:
            def __init__(self, pending: Any = None, *, expired: bool = False) -> None:
                self.pending = pending
                self.expired = expired
                self.pending_calls: list[UUID] = []
                self.resolve_calls: list[Any] = []

            def pending_consent(self, session_id: UUID) -> Any:
                self.pending_calls.append(session_id)
                if self.expired:
                    return None
                if self.pending is not None and self.pending.session_id == session_id:
                    return self.pending
                return None

            async def resolve_consent(self, session_id: UUID, decision: Any) -> Any:
                self.resolve_calls.append((session_id, decision))
                return None

        session_id = uuid4()
        call = ToolCall(id="call_7", name="shell", arguments={"command": "ls"})
        pending = PendingConsent(
            session_id=session_id,
            call=call,
            question="Approve shell? ls",
            expires_at=1_000_000.0,
        )
        gate = FakeGate(pending)
        repository = InMemoryPushSubscriptionRepository()
        auth_app, open_app = _build_api_apps(repository, gate)

        with TestClient(auth_app) as client, TestClient(open_app) as unauth:
            # 401 without a valid token.
            assert unauth.get(f"/sessions/{session_id}/pending-consent").status_code == 401
            assert (
                unauth.get(
                    f"/sessions/{session_id}/pending-consent",
                    headers={"Authorization": "Bearer wrong-token"},
                ).status_code
                == 401
            )

            # 200 with the gate's question/tool/call and the server options in order.
            response = client.get(
                f"/sessions/{session_id}/pending-consent", headers=AUTH_HEADERS
            )
            assert response.status_code == 200, response.text
            assert response.json() == {
                "session_id": str(session_id),
                "tool_name": "shell",
                "tool_call_id": "call_7",
                "question": "Approve shell? ls",
                "options": list(CONSENT_OPTIONS),
            }
            assert gate.pending_calls == [session_id]
            assert gate.resolve_calls == []
            assert gate.pending is pending

            # 404 when the gate has none.
            other_session_id = uuid4()
            none_response = client.get(
                f"/sessions/{other_session_id}/pending-consent", headers=AUTH_HEADERS
            )
            assert none_response.status_code == 404
            assert none_response.json()["detail"] == {
                "error": "not_found",
                "detail": "No pending consent",
            }
            assert gate.pending is pending
            assert gate.resolve_calls == []

            # 404 when the pending is expired (the gate answers None).
            expired_gate = FakeGate(pending, expired=True)
            expired_client, _ = _build_api_apps(repository, expired_gate)
            with TestClient(expired_client) as expired_api:
                expired_response = expired_api.get(
                    f"/sessions/{session_id}/pending-consent", headers=AUTH_HEADERS
                )
                assert expired_response.status_code == 404
                assert expired_gate.pending is pending
                assert expired_gate.resolve_calls == []

            # 404 when host access is disabled (no gate).
            disabled_app, _ = _build_api_apps(repository, None)
            with TestClient(disabled_app) as disabled:
                disabled_response = disabled.get(
                    f"/sessions/{session_id}/pending-consent", headers=AUTH_HEADERS
                )
                assert disabled_response.status_code == 404
                assert disabled_response.json()["detail"]["error"] == "not_found"

        # Every read left the gate untouched: never creates, answers or extends.
        assert gate.pending is pending
        assert gate.resolve_calls == []
        assert gate.pending_calls == [session_id, other_session_id]

    def ac11(self) -> None:
        from cortex.agentic.models import Decision
        from cortex.shared.access import ConsentDecision
        from cortex.shared.loop_events import ResponseDoneEvent, ToolResultEvent, ToolStartEvent
        from cortex.tools import PendingConsent, ToolCall, ToolResult

        class FakeGate:
            def __init__(self, pending: PendingConsent, result: ToolResult) -> None:
                self.pending = pending
                self.result = result
                self.pending_calls: list[UUID] = []
                self.resolve_calls: list[tuple[UUID, ConsentDecision]] = []

            def pending_consent(self, session_id: UUID) -> PendingConsent | None:
                self.pending_calls.append(session_id)
                return self.pending if self.pending.session_id == session_id else None

            async def resolve_consent(
                self, session_id: UUID, decision: ConsentDecision
            ) -> ToolResult | None:
                self.resolve_calls.append((session_id, decision))
                return self.result

        async def direct_resume() -> None:
            session_id = uuid4()
            call = ToolCall(id="call_1", name="shell", arguments={"command": "rm -rf /tmp/x"})
            pending = PendingConsent(
                session_id=session_id,
                call=call,
                question=CONSENT_QUESTION,
                expires_at=1_000_000.0,
            )
            result = ToolResult(
                tool_call_id=call.id,
                tool_name=call.name,
                success=True,
                output="removed",
                execution_time_ms=3.0,
            )
            gate = FakeGate(pending, result)
            reasoner = MagicMock()
            reasoner.reason = AsyncMock(return_value=Decision.respond("Done.", reasoning="resumed"))
            loop = _make_loop(
                reasoner=reasoner,
                executor=MagicMock(),
                event_bus=_RecordingBus(),
                consent_gate=gate,
                session_repository=_fake_session_repo(),
            )

            events = [event async for event in loop.stream_chat(session_id, "approve")]

            assert gate.resolve_calls == [(session_id, ConsentDecision.APPROVE)]
            assert isinstance(events[0], ToolStartEvent)
            assert isinstance(events[1], ToolResultEvent)
            assert events[1].success is True
            assert events[1].output == "removed"
            done = events[-1]
            assert isinstance(done, ResponseDoneEvent)
            assert done.message == "Done."

        asyncio.run(direct_resume())
        self._run_pytest(
            INVARIANT_NODEIDS["N-12"],
            "AC-11 production consent gate wiring",
        )

    def ac12(self) -> None:
        self._require_feature_files(REQUIRED_DEMO_FILES)
        nodeids = self._invariant_nodeids(["N-1", "N-2", "N-3", "N-7", "N-12"])
        nodeids.append(
            "tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses"
        )
        self._run_pytest(nodeids, "AC-12 invariants N-1,N-2,N-3,N-7,N-12")

    # ── Flutter/mobile steps: AC-13 .. AC-29 ───────────────────────────────

    def ac13(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "a backgrounded turn entering complete raises exactly one notification",
                "a backgrounded turn failing raises one notification with the error",
                "a backgrounded consent halt raises one notification with the question",
                "resumed suppresses local notifications: the screen is the notification",
                "the same key always maps to the same 31-bit id",
            ],
        )

    def ac14(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "a polled goal reaching terminal raises one notification only while backgrounded",
                "the terminal notification fires only on the non-terminal -> terminal transition",
                "reopening an already-terminal goal never notifies, even when backgrounded",
                "a goal polled to terminal while resumed does not notify",
            ],
        )

    def ac15(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "the rationale is never shown while unpaired",
                "after pairing the rationale explains notifications and Not now is remembered",
                "Not now saves the answer and the rationale never shows again",
                "Turn on notifications asks the OS for permission and saves the answer",
                "denied permission shows in Status and the app still works",
                "shows the permission state, the push subscription and the footer truth",
                "shows not registered when there is no subscription",
            ],
        )
        lib = self._mobile_lib()
        for needle in ("Turn on notifications", "Open system settings", "Not now"):
            assert needle in lib, f"mobile/lib is missing the permission/status copy {needle!r}"

    def ac16(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "the same key twice shows one notification",
                "the same key always maps to the same 31-bit id",
                "keys that differ by one character map to different ids",
                "local and push keys agree: the turn/consent/goal prefixes are the D3 keys",
                "the notification tap payload round-trips a session or a goal",
                "a goal notification tap opens GoalDetailScreen by id, every time",
                "a consent tap opens Chat, shows the loading card then the frozen card, "
                "and sends the label verbatim",
                "a cold-start launch target opens the goal detail once",
            ],
        )

    def ac17(self) -> None:
        self._require_feature_files(
            [
                "mobile/test/notifications_test.dart",
                "mobile/test/design_system_test.dart",
                "mobile/android/app/src/main/AndroidManifest.xml",
                "mobile/pubspec.yaml",
            ]
        )
        output = self._flutter_tests()
        self._assert_dart_witnesses(output, LOCAL_NOTIFICATION_WITNESSES)
        self._assert_dart_witnesses(output, DESIGN_SYSTEM_WITNESSES)
        self._flutter_analyze()
        self._run_pytest(
            [
                "tests/unit/test_mobile_notifications.py::test_mobile_manifest_and_pubspec_declare_notifications",
                "tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses",
            ],
            "AC-17 mobile manifest and local witnesses",
        )

    def ac18(self) -> None:
        nodeids = self._invariant_nodeids(["N-4", "N-9"])
        nodeids.append(
            "tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses"
        )
        self._run_pytest(nodeids, "AC-18 invariants N-4 app, N-9")

    def ac19(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(output, PAIRING_WITNESSES)
        self._run_pytest(
            [
                "tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_upsert_by_endpoint_is_idempotent",
                "tests/unit/api/test_notifications_routes.py::TestRemoveSubscription::test_delete_existing_and_unknown_id_return_204",
                "tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses",
            ],
            "AC-19 pairing/unpairing",
        )

    def ac20(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "isUnifiedPushBackground is true only when the flag is present",
                "appNotificationFromPayload maps a goal_terminal to an exact AppNotification",
                "a push delivered through the registrar seam reaches the one show path",
                "a push message is rendered from facts, never from server text",
                "runUnifiedPushBackground wires the injected registrar to the gateway",
                "a goal_terminal payload decodes to its exact facts",
                "a completed goal names the outcome and shows the description",
                "a failed goal joins the description and the error",
                "a goal notification tap opens GoalDetailScreen by id, every time",
                "a cold-start launch target opens the goal detail once",
            ],
        )
        lib = self._mobile_lib()
        for needle in ("Goal completed", "Goal failed"):
            assert needle in lib, f"mobile/lib is missing the composed title {needle!r}"
        pubspec = (self.root / "mobile" / "pubspec.yaml").read_text(encoding="utf-8")
        assert "unifiedpush:" in pubspec
        compose = (self.root / "docker-compose.yml").read_text(encoding="utf-8")
        assert re.search(r"^\s*ntfy:\s*$", compose, re.MULTILINE), "docker-compose has no ntfy service"

    def ac21(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "push and local for the same key produce one notification",
                "the same key twice shows one notification",
                "unknown kind is ignored",
                "unknown or malformed push payloads are ignored",
                "appNotificationFromPayload ignores unknown and malformed payloads",
                "missing required ids yield null, never a throw",
                "non-JSON and non-object payloads are null, never an exception",
            ],
        )
        self._run_pytest(
            INVARIANT_NODEIDS["N-4"],
            "AC-21 dedupe key witness",
        )

    def ac22(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "the Python module is where the notification vocabulary lives",
                "the app kinds equal NotificationKind in models.py",
                "the wire key sets pinned on both sides",
                "the keys the publisher emits are the keys the app decoder accepts",
            ],
        )
        self._run_pytest(
            [
                "tests/unit/test_mobile_notifications.py::test_dart_wire_kind_constants_equal_python_source",
                "tests/unit/test_mobile_notifications.py::test_dart_payload_key_templates_match_python_keys",
            ],
            "AC-22 Dart/Python contract",
        )

    def ac23(self) -> None:
        self._flutter_analyze()
        self._flutter_tests()
        mobile_app = self.root / "docs" / "specs" / "mobile-app.md"
        assert mobile_app.is_file(), f"missing {mobile_app}"
        mobile_app_text = mobile_app.read_text(encoding="utf-8")
        assert "mobile-notifications.md" in mobile_app_text
        assert "ntfy" in mobile_app_text
        assert "Push notifications are no longer deferred" in mobile_app_text, (
            "mobile-app.md still lists push notifications as deferred"
        )
        assert "Not done" in mobile_app_text
        not_done = mobile_app_text.split("## Not done", 1)[1]
        assert "Push notifications are no longer deferred" in not_done
        adr = self.root / "docs" / "adr" / "0032-flutter-mobile-client.md"
        assert adr.is_file(), f"missing {adr}"
        adr_text = adr.read_text(encoding="utf-8")
        assert "The notification feature" in adr_text
        assert "ADR-0034" in adr_text
        assert "mobile-notifications.md" in adr_text
        assert "push subscriptions" in adr_text
        self._run_pytest(
            [
                "tests/unit/test_mobile_notifications.py::test_mobile_manifest_and_pubspec_declare_notifications",
                "tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses",
            ],
            "AC-23 mobile docs and manifest",
        )

    def ac24(self) -> None:
        nodeids = self._invariant_nodeids(["N-4", "N-11"])
        nodeids.append(
            "tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses"
        )
        self._run_pytest(nodeids, "AC-24 invariants N-4, N-11")
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "push and local for the same key produce one notification",
                "a push message is rendered from facts, never from server text",
                "the app kinds equal NotificationKind in models.py",
                "the wire key sets pinned on both sides",
            ],
        )

    def ac25(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "appNotificationFromPayload maps a consent_pending to an exact AppNotification",
                "a consent_pending payload decodes to its exact facts",
                "a consent request says what waits, or a sentence when the question is empty",
                "answer/option/action fields sent along are ignored, never rendered",
                "a push message is rendered from facts, never from server text",
                "a consent tap opens Chat, shows the loading card then the frozen card, "
                "and sends the label verbatim",
            ],
        )
        assert "Consent needed" in self._mobile_lib()
        self._run_pytest(
            [
                "tests/unit/test_mobile_notifications.py::test_dart_consent_flow_has_no_notification_actions",
                "tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses",
            ],
            "AC-25 consent notification no actions",
        )

    def ac26(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "a consent tap opens Chat, shows the loading card then the frozen card, "
                "and sends the label verbatim",
                "a 404 pending-consent read leaves the stored question as text and no card",
                "a failed pending-consent read leaves no card and the composer active",
            ],
        )
        lib = self._mobile_lib()
        for needle in (
            "Checking for a pending consent…",
            "ConsentCheckingCard",
            "ConsentCardView",
            "Pending call: ",
        ):
            assert needle in lib, f"mobile/lib is missing the consent card copy/layout {needle!r}"

    def ac27(self) -> None:
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "a consent tap opens Chat, shows the loading card then the frozen card, "
                "and sends the label verbatim",
                "the app offers exactly CONSENT_OPTIONS, in order",
                "every option parses back as a decision, so no label is dead weight",
                "the answers are not prettified for the UI",
                "the Python module is where the consent parser lives",
                "the same key always maps to the same 31-bit id",
            ],
        )
        files = self._mobile_lib_files()
        parts = files["src/ui/chat/parts.dart"]
        consent = files["src/api/consent.dart"]
        for label in ("'approve'", "'approve for this session'", "'deny'"):
            assert label in consent, f"consent.dart is missing the label {label}"
        assert "onAnswer?.call(option)" in parts, "the card does not send the tapped label verbatim"
        assert "for (final option in part.options.isEmpty ? consentOptions : part.options)" in parts
        for needle in ("Answer sent: ", "Pending call: "):
            assert needle in parts, f"parts.dart is missing the answered marker {needle!r}"

    def ac28(self) -> None:
        mockup_path = self.root / ".scratch" / "product-review" / "mobile-notifications" / "index.html"
        assert mockup_path.is_file(), f"missing product-review mockup {mockup_path}"
        mockup = mockup_path.read_text(encoding="utf-8")
        lib = self._mobile_lib()
        shared_strings = [
            "Goal completed",
            "Goal failed",
            "Consent needed",
            "Open system settings",
            "Turn on notifications",
            "Checking for a pending consent…",
            "Pending call: ",
        ]
        for needle in shared_strings:
            assert needle in mockup, f"the product-review mockup is missing {needle!r}"
            assert needle in lib, f"mobile/lib is missing the mockup copy {needle!r}"
        output = self._flutter_tests()
        self._assert_dart_witnesses(output, DESIGN_SYSTEM_WITNESSES)
        self._assert_dart_witnesses(output, CONSENT_OPTIONS_WITNESSES)
        self._flutter_analyze()

    def ac29(self) -> None:
        nodeids = self._invariant_nodeids(["N-1", "N-2"])
        nodeids.extend(
            [
                "tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses",
                "tests/unit/test_mobile_notifications.py::test_dart_consent_options_rendered_from_part",
            ]
        )
        self._run_pytest(nodeids, "AC-29 invariants N-1 app, N-2 app")
        output = self._flutter_tests()
        self._assert_dart_witnesses(
            output,
            [
                "answer/option/action fields sent along are ignored, never rendered",
                "a consent_pending payload decodes to its exact facts",
                "the app offers exactly CONSENT_OPTIONS, in order",
                "the app kinds equal NotificationKind in models.py",
                "a consent tap opens Chat, shows the loading card then the frozen card, "
                "and sends the label verbatim",
            ],
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Demo script for mobile-notifications (#249, #258-#262): AC-1..AC-29."
    )
    parser.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help="Repository root (default: derived from the script path)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Write the transcript to this path (teed with stdout)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve()
    out_path = Path(args.out).resolve() if args.out else None
    transcript = Transcript(out_path)
    try:
        transcript.emit(f"mobile-notifications demo (root={root})")
        src_path = str(root / "src")
        if src_path not in sys.path:
            sys.path.insert(0, src_path)
        else:
            sys.path.remove(src_path)
            sys.path.insert(0, src_path)
        return Demo(root, transcript).run()
    finally:
        transcript.close()


if __name__ == "__main__":
    raise SystemExit(main())
