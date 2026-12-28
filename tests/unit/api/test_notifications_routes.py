"""Route-level tests for /notifications/subscriptions and pending-consent (#258, #259).

The app is the real `create_app()` with the auth and dependency seams
overridden; the repository is the in-memory implementation and the gate is a
fake so no DB or sidecar is touched.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_consent_gate, get_push_subscription_repository
from cortex.main import create_app
from cortex.notifications import InMemoryPushSubscriptionRepository
from cortex.shared.access import CONSENT_OPTIONS, ConsentDecision
from cortex.tools import PendingConsent, ToolCall, ToolResult

AUTH_HEADERS = {"Authorization": "Bearer dummy-key"}


class FakeGate:
    """A read-only ConsentGate double that records every call."""

    def __init__(self, pending: PendingConsent | None = None) -> None:
        self.pending = pending
        self.pending_calls: list[UUID] = []
        self.resolve_calls: list[tuple[UUID, ConsentDecision]] = []

    def pending_consent(self, session_id: UUID) -> PendingConsent | None:
        self.pending_calls.append(session_id)
        if self.pending is not None and self.pending.session_id == session_id:
            return self.pending
        return None

    async def resolve_consent(
        self, session_id: UUID, decision: ConsentDecision
    ) -> ToolResult | None:
        self.resolve_calls.append((session_id, decision))
        return None


def build_client(
    repository: Any = None,
    gate: FakeGate | None = None,
    *,
    authenticate: bool = True,
) -> TestClient:
    """The real FastAPI app with auth, repository and gate seams overridden."""
    settings = MagicMock()
    settings.version = "0.1.0"
    with patch("cortex.main.get_settings", return_value=settings):
        app = create_app()
    if authenticate:
        app.dependency_overrides[get_api_key] = lambda: "dummy-key"
    app.dependency_overrides[get_push_subscription_repository] = lambda: (
        repository if repository is not None else InMemoryPushSubscriptionRepository()
    )
    app.dependency_overrides[get_consent_gate] = lambda: gate
    return TestClient(app)


def _pending(session_id: UUID, *, question: str = "Approve shell? ls") -> PendingConsent:
    return PendingConsent(
        session_id=session_id,
        call=ToolCall(id="call_7", name="shell", arguments={"command": "ls"}),
        question=question,
        expires_at=1_000_000.0,
    )


# ─── POST /notifications/subscriptions ─────────────────────────────────────


class TestRegisterSubscription:
    def test_subscription_routes_require_bearer_token(self) -> None:
        """N-8: missing or invalid Bearer token -> 401 on both writes."""
        client = build_client(authenticate=False)

        post = client.post(
            "/notifications/subscriptions",
            json={"endpoint": "https://ntfy.example/alice"},
        )
        assert post.status_code == 401, post.text

        bad = client.post(
            "/notifications/subscriptions",
            headers={"Authorization": "Bearer wrong-token"},
            json={"endpoint": "https://ntfy.example/alice"},
        )
        assert bad.status_code == 401, bad.text

        delete = client.delete(
            f"/notifications/subscriptions/{uuid4()}",
        )
        assert delete.status_code == 401, delete.text

        bad_delete = client.delete(
            f"/notifications/subscriptions/{uuid4()}",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert bad_delete.status_code == 401, bad_delete.text

    def test_register_returns_the_row_with_exact_response_fields(self) -> None:
        client = build_client()

        response = client.post(
            "/notifications/subscriptions",
            headers=AUTH_HEADERS,
            json={"endpoint": "https://ntfy.example/alice", "device_label": "Pixel"},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {
            "id",
            "endpoint",
            "device_label",
            "created_at",
            "updated_at",
        }
        assert body["endpoint"] == "https://ntfy.example/alice"
        assert body["device_label"] == "Pixel"
        UUID(body["id"])

    def test_upsert_by_endpoint_is_idempotent(self) -> None:
        """N-8: the same endpoint keeps one row and the same id."""
        repository = InMemoryPushSubscriptionRepository()
        client = build_client(repository)

        first = client.post(
            "/notifications/subscriptions",
            headers=AUTH_HEADERS,
            json={"endpoint": "https://ntfy.example/alice", "device_label": "Pixel"},
        )
        second = client.post(
            "/notifications/subscriptions",
            headers=AUTH_HEADERS,
            json={"endpoint": "https://ntfy.example/alice"},
        )

        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert second.json()["id"] == first.json()["id"]
        assert second.json()["device_label"] == "Pixel"
        rows = asyncio.run(repository.list_all())
        assert [row.endpoint for row in rows] == ["https://ntfy.example/alice"]

    @pytest.mark.parametrize(
        "endpoint",
        [
            "not-a-url",
            "/relative/topic",
            "ftp://ntfy.example/alice",
            "http://",
            "http:///topic",
            "https://ntfy.example/topic with space",
            "https://ntfy.example/topic\nnewline",
            "https://ntfy.example/" + "a" * 2100,
            "",
        ],
    )
    def test_non_http_endpoint_is_rejected(self, endpoint: str) -> None:
        """N-8: only absolute http/https URLs <= 2048 chars are accepted."""
        client = build_client()

        response = client.post(
            "/notifications/subscriptions",
            headers=AUTH_HEADERS,
            json={"endpoint": endpoint},
        )

        assert response.status_code == 422, f"{endpoint!r}: {response.status_code} {response.text}"

    def test_device_label_longer_than_120_is_rejected(self) -> None:
        client = build_client()

        response = client.post(
            "/notifications/subscriptions",
            headers=AUTH_HEADERS,
            json={
                "endpoint": "https://ntfy.example/alice",
                "device_label": "x" * 121,
            },
        )

        assert response.status_code == 422, response.text

    def test_device_label_of_120_is_accepted(self) -> None:
        client = build_client()

        response = client.post(
            "/notifications/subscriptions",
            headers=AUTH_HEADERS,
            json={
                "endpoint": "https://ntfy.example/alice",
                "device_label": "x" * 120,
            },
        )

        assert response.status_code == 200, response.text


# ─── DELETE /notifications/subscriptions/{id} ──────────────────────────────


class TestRemoveSubscription:
    def test_delete_existing_and_unknown_id_return_204(self) -> None:
        repository = InMemoryPushSubscriptionRepository()
        subscription = asyncio.run(
            repository.upsert("https://ntfy.example/alice", "Pixel")
        )
        client = build_client(repository)

        first = client.delete(
            f"/notifications/subscriptions/{subscription.id}", headers=AUTH_HEADERS
        )
        second = client.delete(
            f"/notifications/subscriptions/{subscription.id}", headers=AUTH_HEADERS
        )
        unknown = client.delete(
            f"/notifications/subscriptions/{uuid4()}", headers=AUTH_HEADERS
        )

        assert first.status_code == 204
        assert first.content == b""
        assert second.status_code == 204
        assert unknown.status_code == 204
        assert asyncio.run(repository.list_all()) == []

    def test_delete_rejects_a_malformed_uuid(self) -> None:
        client = build_client()

        response = client.delete(
            "/notifications/subscriptions/not-a-uuid", headers=AUTH_HEADERS
        )

        assert response.status_code == 422, response.text


# ─── GET /sessions/{session_id}/pending-consent ────────────────────────────


class TestPendingConsent:
    def test_pending_consent_requires_a_bearer_token(self) -> None:
        client = build_client(gate=FakeGate(None), authenticate=False)

        missing = client.get(f"/sessions/{uuid4()}/pending-consent")
        bad = client.get(
            f"/sessions/{uuid4()}/pending-consent",
            headers={"Authorization": "Bearer wrong-token"},
        )

        assert missing.status_code == 401, missing.text
        assert bad.status_code == 401, bad.text

    def test_pending_consent_returns_the_gate_record_and_server_options(self) -> None:
        """N-2: 200 carries the gate's fields and exactly CONSENT_OPTIONS in order."""
        session_id = uuid4()
        pending = _pending(session_id)
        gate = FakeGate(pending)
        client = build_client(gate=gate)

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

    def test_pending_consent_returns_404_when_the_gate_has_none(self) -> None:
        gate = FakeGate(None)
        client = build_client(gate=gate)

        response = client.get(
            f"/sessions/{uuid4()}/pending-consent", headers=AUTH_HEADERS
        )

        assert response.status_code == 404
        assert response.json()["detail"] == {
            "error": "not_found",
            "detail": "No pending consent",
        }

    def test_pending_consent_returns_404_when_the_pending_expired(self) -> None:
        """An expired pending reads as None from the gate, so the route answers 404."""
        session_id = uuid4()
        gate = FakeGate(None)
        client = build_client(gate=gate)

        response = client.get(
            f"/sessions/{session_id}/pending-consent", headers=AUTH_HEADERS
        )

        assert response.status_code == 404
        assert gate.resolve_calls == []

    def test_pending_consent_returns_404_when_the_gate_is_disabled(self) -> None:
        client = build_client(gate=None)

        response = client.get(
            f"/sessions/{uuid4()}/pending-consent", headers=AUTH_HEADERS
        )

        assert response.status_code == 404
        assert response.json()["detail"]["error"] == "not_found"

    def test_pending_consent_rejects_a_malformed_uuid(self) -> None:
        client = build_client(gate=FakeGate(None))

        response = client.get("/sessions/not-a-uuid/pending-consent", headers=AUTH_HEADERS)

        assert response.status_code == 422, response.text

    def test_pending_consent_route_truth(self) -> None:
        """N-3: 200 iff an answerable pending exists; the read never mutates the gate."""
        session_id = uuid4()
        pending = _pending(session_id)
        gate = FakeGate(pending)
        client = build_client(gate=gate)

        live = client.get(
            f"/sessions/{session_id}/pending-consent", headers=AUTH_HEADERS
        )
        assert live.status_code == 200
        assert gate.pending is pending
        assert gate.resolve_calls == []

        # The same route answers 404 for another session with no pending.
        other = client.get(
            f"/sessions/{uuid4()}/pending-consent", headers=AUTH_HEADERS
        )
        assert other.status_code == 404

        # No pending at all, and no gate at all, are both 404.
        for no_pending_client in (
            build_client(gate=FakeGate(None)),
            build_client(gate=None),
        ):
            response = no_pending_client.get(
                f"/sessions/{session_id}/pending-consent", headers=AUTH_HEADERS
            )
            assert response.status_code == 404
        assert gate.pending is pending
        assert gate.resolve_calls == []
