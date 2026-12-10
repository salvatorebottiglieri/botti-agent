"""Pytest configuration for asyncio tests."""

import os
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from cortex.memory.evidence_store import Evidence, EvidenceStore, Observation
from cortex.memory.models import Fact, FactMutability
from tests.settings_env import SETTINGS_ENV_NAMES, SETTINGS_ENV_PREFIXES


@pytest.fixture(autouse=True)
def _no_ambient_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Strip every settings variable from the ambient environment (CFG4).

    With the environment outranking constructor arguments (ADR-0019), an
    ambient variable from the developer's shell silently rewrites the value a
    test passed as a kwarg. Deleted here, case-insensitively: every name in
    ``tests.settings_env.SETTINGS_ENV_NAMES`` (the slice namespaces and the root
    ``Settings``' own field names — ``APP``, ``VERSION``, …) and every name
    carrying one of ``SETTINGS_ENV_PREFIXES``. Tests that need one of these
    variables set it themselves; none relies on a process-start default.

    Residual hole: a slice that drops its ``env_prefix`` and reads a bare field
    name outside those prefixes escapes the scrub — the name lists are only as
    complete as ``SETTINGS_ENV_PREFIXES`` plus the root's fields.
    """
    for name in [
        name
        for name in os.environ
        if name.upper() in SETTINGS_ENV_NAMES or name.upper().startswith(SETTINGS_ENV_PREFIXES)
    ]:
        monkeypatch.delenv(name)


# pytest-asyncio handles event loop setup automatically
# No custom event_loop_policy fixture needed


class FakeFactRepository:
    """In-memory ``FactRepository`` stand-in that generates ids like Postgres.

    Shared by ``tests/memory`` and ``tests/validation/abduction`` (#224): the
    write returns a copy with a fresh id, so a test can never mistake the object
    it passed for the row that was stored.
    """

    def __init__(self) -> None:
        self.facts: dict[UUID, Fact] = {}
        self.stored_confidences: list[float] = []
        self.update_keys: list[set[str]] = []
        self.retracted: list[UUID] = []

    async def get_by_symbolic_repr(self, symbolic_repr: str) -> Fact | None:
        for fact in self.facts.values():
            if fact.symbolic_repr == symbolic_repr and fact.retracted_at is None:
                return fact
        return None

    async def store(self, fact: Fact) -> Fact:
        self.stored_confidences.append(fact.confidence)
        stored = replace(fact)
        stored.id = uuid4()  # the repository's INSERT does not send the model id
        self.facts[stored.id] = stored
        return stored

    async def update(self, fact_id: UUID, updates: dict[str, Any]) -> Fact | None:
        self.update_keys.append(set(updates))
        fact = self.facts.get(fact_id)
        if fact is None:
            return None
        for key, value in updates.items():
            setattr(fact, key, value)
        return fact

    async def get(self, fact_id: UUID) -> Fact | None:
        return self.facts.get(fact_id)

    async def retract(self, fact_id: UUID, reason: str | None = None) -> None:
        self.retracted.append(fact_id)
        fact = self.facts.get(fact_id)
        if fact is not None:
            fact.retracted_at = datetime.now(UTC)


class FakeAsyncEvidenceStore:
    """Async adapter over the real in-memory ``EvidenceStore``.

    The real Postgres store reads the fact's current value from ``facts`` on
    every recompute and writes the posterior back to ``facts.confidence``; this
    adapter mirrors both effects, so the confidence under test is the evidence
    engine's own number and the rule is the one every fact goes through.
    """

    def __init__(self, repository: FakeFactRepository) -> None:
        self._repository = repository
        self._store = EvidenceStore()

    async def record(
        self, fact: Fact, observation: Observation | None = None
    ) -> Evidence | None:
        row = self._store.record(fact, observation)
        if row is not None or FactMutability(fact.mutability) == FactMutability.STATIC:
            await self._sync_confidence(fact.id)
        return row

    async def get_confidence(self, fact_id: UUID) -> float:
        return self._store.get_confidence(fact_id)

    async def recompute(self, fact_id: UUID | None = None, *, now: datetime) -> None:
        if fact_id is None:
            await self.sweep(now)
            return
        await self._sync_value(fact_id)
        self._store.recompute(fact_id, now=now)
        await self._sync_confidence(fact_id)

    async def sweep(self, now: datetime) -> None:
        for fact_id in list(self._repository.facts):
            await self._sync_value(fact_id)
        self._store.sweep(now)
        for fact_id in list(self._repository.facts):
            await self._sync_confidence(fact_id)

    async def evidence_for(self, fact_id: UUID) -> list[Evidence]:
        return self._store.evidence_for(fact_id)

    async def _sync_value(self, fact_id: UUID) -> None:
        fact = await self._repository.get(fact_id)
        if fact is not None and fact_id in self._store._facts:
            self._store.record(fact)  # value-change sync: no evidence, no recompute

    async def _sync_confidence(self, fact_id: UUID) -> None:
        fact = await self._repository.get(fact_id)
        if fact is not None:
            fact.confidence = self._store.get_confidence(fact_id)


@pytest.fixture
def fact_repository() -> FakeFactRepository:
    """A fresh in-memory ``FactRepository`` for the test (#224)."""
    return FakeFactRepository()


@pytest.fixture
def evidence_store(fact_repository: FakeFactRepository) -> FakeAsyncEvidenceStore:
    """The evidence store over the test's own repository: the real engine, mirrored writes (#224)."""
    return FakeAsyncEvidenceStore(fact_repository)
