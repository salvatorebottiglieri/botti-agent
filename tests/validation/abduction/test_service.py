"""Tests for ``AbductionService.abduce`` (#219): the model proposes, the engine judges.

The service is the one orchestration of the stage (ADR-0028 § Decision 2): one
prompt, one strict-JSON parse, one gate verdict per candidate, and a write only
for the survivor — the belief through the real ``FactStore`` (so the evidence
engine owns its confidence), the explanation through the concept repository, the
announcement through the real ``EventEmitter``. A rejected or malformed answer
is no write and no exception: the model never breaks the stage.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from cortex.events.base import BaseEvent
from cortex.events.bus import EventBus
from cortex.events.emitter import EventEmitter
from cortex.events.types import EventTypes
from cortex.llm.models import ChatMessage, ChatResult, Role
from cortex.memory.evidence_store import PRIOR, update_rule
from cortex.memory.fact_store import FactStore
from cortex.memory.models import Concept, Fact, FactMutability, FactType
from cortex.validation import (
    ABDUCTION_PRIOR,
    ABDUCTION_SALIENCE,
    AbductionGate,
    AbductionService,
)
from cortex.validation.logic_engine import LogicEngine, fact_atom
from cortex.validation.service import ConceptValidationService

if TYPE_CHECKING:
    from tests.conftest import FakeAsyncEvidenceStore, FakeFactRepository


class FakeConceptRepository:
    """In-memory ``ConceptRepository``: every stored explanation is kept as-is."""

    def __init__(self) -> None:
        self.concepts: list[Concept] = []

    async def store(self, concept: Concept) -> Concept:
        stored = replace(concept)
        stored.id = uuid4()
        self.concepts.append(stored)
        return stored

    def symbolic_reprs(self) -> list[str]:
        return [concept.symbolic_repr for concept in self.concepts]


class ScriptedLLM:
    """A scripted ``LLMClient``: one canned answer per call, no network."""

    def __init__(self, *contents: str | None, raises: Exception | None = None) -> None:
        self._contents = list(contents)
        self._raises = raises
        self.calls: list[list[ChatMessage]] = []

    async def chat(self, messages: list[ChatMessage], **kwargs: Any) -> ChatResult:
        self.calls.append(messages)
        if self._raises is not None:
            raise self._raises
        content = self._contents.pop(0) if self._contents else None
        return ChatResult(message=ChatMessage(role=Role.ASSISTANT, content=content))


HOME = Fact(
    type=FactType.LOCATION,
    symbolic_repr="location.home",
    natural_lang_repr="The user is at home",
)

# The bridging rule a model proposes: if the user is sick, they are at home.
BRIDGE_HOME = "location('user','home') <= hypothesis('user','user.sick')"
# An invalid candidate: its rule derives the office, never the observation.
BRIDGE_OFFICE = "location('user','office') <= hypothesis('user','user.tired')"

SICK: dict[str, Any] = {
    "symbolic_repr": "user.sick",
    "natural_lang_repr": "The user may be unwell",
    "proof_chain": [BRIDGE_HOME],
}
TIRED: dict[str, Any] = {
    "symbolic_repr": "user.tired",
    "natural_lang_repr": "The user is tired",
    "proof_chain": [BRIDGE_OFFICE],
}

EXPECTED_CONFIDENCE = update_rule(PRIOR, ABDUCTION_PRIOR, "llm")


def response(*hypotheses: dict[str, Any]) -> str:
    """The strict JSON body a model returns for the given hypotheses."""
    return json.dumps({"hypotheses": list(hypotheses)})


def numbers_in(value: object) -> list[float]:
    """Every number the response mentions, so a stored confidence can be compared to it."""
    if isinstance(value, dict):
        return [number for item in value.values() for number in numbers_in(item)]
    if isinstance(value, list):
        return [number for item in value for number in numbers_in(item)]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [float(value)]
    return []


class Harness:
    """The service over the real engine, the real ``FactStore`` and recording fakes."""

    def __init__(
        self,
        *contents: str | None,
        repository: FakeFactRepository,
        evidence: FakeAsyncEvidenceStore,
        raises: Exception | None = None,
        announce: bool = True,
    ) -> None:
        self.repository = repository
        self.evidence = evidence
        self.fact_store = FactStore(self.repository, evidence_store=self.evidence)
        self.concepts = FakeConceptRepository()
        self.llm = ScriptedLLM(*contents, raises=raises)
        self.events: list[BaseEvent] = []
        bus = MagicMock(spec=EventBus)
        bus.publish = AsyncMock(side_effect=self.events.append)
        emitter = EventEmitter(bus, "validation") if announce else None
        self.service = AbductionService(
            self.llm,
            fact_repository=self.repository,
            fact_store=self.fact_store,
            concept_repository=self.concepts,
            gate=AbductionGate(ConceptValidationService(LogicEngine())),
            emitter=emitter,
        )


class TestAcceptedCandidate:
    """One accepted hypothesis is a belief, an explanation and one announcement."""

    async def test_one_valid_and_one_invalid_hypothesis_store_exactly_the_valid_one(
        self, fact_repository, evidence_store
    ):
        """Witness: the count is 1 everywhere, so a gate verdict, not the parser, decides."""
        harness = Harness(
            response(SICK, TIRED), repository=fact_repository, evidence=evidence_store
        )

        beliefs = await harness.service.abduce(HOME)

        assert len(beliefs) == 1
        belief = beliefs[0]
        assert belief.type == FactType.CONCEPT
        assert belief.mutability == FactMutability.MUTABLE
        assert belief.symbolic_repr == "user.sick"
        assert belief.payload["derivation_method"] == "abduction"
        assert belief.layer == 1
        assert belief.natural_lang_repr == "The user may be unwell (explains: The user is at home)"

        assert [fact.symbolic_repr for fact in harness.repository.facts.values()] == ["user.sick"]
        assert harness.concepts.symbolic_reprs() == ["user.sick"]

        concept = harness.concepts.concepts[0]
        assert concept.derivation_method == "abduction"
        assert concept.validated is True
        assert concept.source_facts == [HOME.id, belief.id]
        assert concept.confidence == pytest.approx(belief.confidence)
        assert concept.proof_chain.splitlines()[-1] == fact_atom(HOME)

        assert len(harness.events) == 1
        event = harness.events[0]
        assert event.type == EventTypes.CONCEPT_ABDUCED
        assert event.type == "concept.abduced"
        assert event.payload["observation_fact_id"] == str(HOME.id)
        assert event.payload["fact_id"] == str(belief.id)
        assert event.payload["concept_id"] == str(concept.id)
        assert event.payload["hypothesis"] == "user.sick"
        assert event.payload["confidence"] == pytest.approx(belief.confidence)
        assert event.payload["proof_chain"][-1] == fact_atom(HOME)
        assert isinstance(event.payload["timestamp"], float)
        assert event.metadata.salience == ABDUCTION_SALIENCE

    async def test_the_invalid_hypothesis_leaves_nothing_anywhere(
        self, fact_repository, evidence_store
    ):
        """Witness: asserted over the whole store, not only the returned list."""
        harness = Harness(
            response(SICK, TIRED), repository=fact_repository, evidence=evidence_store
        )

        await harness.service.abduce(HOME)

        assert "user.tired" not in [fact.symbolic_repr for fact in harness.repository.facts.values()]
        assert "user.tired" not in harness.concepts.symbolic_reprs()
        assert [event.payload["hypothesis"] for event in harness.events] == ["user.sick"]
        assert all(event.type == EventTypes.CONCEPT_ABDUCED for event in harness.events)

    async def test_the_stored_confidence_is_the_evidence_engines_and_never_the_models(
        self, fact_repository, evidence_store
    ):
        """Witness: 0.99 in the body is ignored; the strength handed over is ABDUCTION_PRIOR."""
        body = response({**SICK, "confidence": 0.99})
        harness = Harness(body, repository=fact_repository, evidence=evidence_store)

        (belief,) = await harness.service.abduce(HOME)

        assert belief.confidence < 0.5
        assert belief.confidence == pytest.approx(EXPECTED_CONFIDENCE)
        assert belief.confidence not in numbers_in(json.loads(body))
        (row,) = await harness.evidence.evidence_for(belief.id)
        assert row.strength == ABDUCTION_PRIOR
        assert row.source_type == "llm"
        assert row.source_id == f"abduction:{HOME.id}"

    async def test_the_payload_names_the_observation_it_explains(
        self, fact_repository, evidence_store
    ):
        """Witness: no belief without a justification — the id and the atom are the observation's."""
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)

        (belief,) = await harness.service.abduce(HOME)

        explains = belief.payload["explains"]
        assert explains["fact_id"] == str(HOME.id)
        assert explains["atom"] == fact_atom(HOME)
        assert belief.payload["proof_chain"][-1] == fact_atom(HOME)
        assert belief.payload["proof_chain"][:-1] == [
            BRIDGE_HOME,
            "hypothesis('user','user.sick')",
        ]


class TestIdempotence:
    """A second pass over the same observation writes no row and records no evidence."""

    async def test_two_passes_leave_one_fact_one_confidence_and_one_event(
        self, fact_repository, evidence_store
    ):
        """Witness: the confidence is unchanged, so no evidence was recorded for our own hypothesis."""
        harness = Harness(
            response(SICK), response(SICK), repository=fact_repository, evidence=evidence_store
        )

        first = await harness.service.abduce(HOME)
        (confidence_after_first,) = [fact.confidence for fact in harness.repository.facts.values()]
        second = await harness.service.abduce(HOME)

        assert len(first) == 1
        assert second == []
        assert len(harness.repository.facts) == 1
        assert [fact.confidence for fact in harness.repository.facts.values()] == [
            confidence_after_first
        ]
        assert len(await harness.evidence.evidence_for(first[0].id)) == 1
        assert len(harness.concepts.concepts) == 1
        assert len(harness.events) == 1


class TestTheModelNeverBreaksTheStage:
    """A provider error or a malformed answer is no candidates, not an exception."""

    @pytest.mark.parametrize(
        "casualty",
        ["raises", "content-none", "not-json", "empty-list"],
    )
    async def test_a_failure_is_an_empty_answer_and_no_write(
        self, fact_repository, evidence_store, casualty: str
    ):
        """Witness: every failure mode returns [] and the whole store stays empty."""
        if casualty == "raises":
            harness = Harness(
                repository=fact_repository,
                evidence=evidence_store,
                raises=RuntimeError("provider is down"),
            )
        elif casualty == "content-none":
            harness = Harness(None, repository=fact_repository, evidence=evidence_store)
        elif casualty == "not-json":
            harness = Harness("not json", repository=fact_repository, evidence=evidence_store)
        else:
            harness = Harness(
                '{"hypotheses": []}',
                repository=fact_repository,
                evidence=evidence_store,
            )

        beliefs = await harness.service.abduce(HOME)

        assert beliefs == []
        assert harness.repository.facts == {}
        assert harness.concepts.concepts == []
        assert harness.events == []

    async def test_an_observation_that_is_not_a_datalog_atom_is_no_question_at_all(
        self, fact_repository, evidence_store
    ):
        """Witness: chat is never called, so an unanswerable observation costs no tokens."""
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)
        not_an_atom = Fact()

        beliefs = await harness.service.abduce(not_an_atom)

        assert beliefs == []
        assert harness.llm.calls == []
        assert harness.repository.facts == {}
        assert harness.events == []


class TestAnnouncement:
    """Without an emitter the write still happens; nothing is announced."""

    async def test_no_emitter_still_stores_and_announces_nothing(
        self, fact_repository, evidence_store
    ):
        """Witness: the belief is stored and the bus saw nothing, so the emit is optional."""
        harness = Harness(
            response(SICK), repository=fact_repository, evidence=evidence_store, announce=False
        )

        beliefs = await harness.service.abduce(HOME)

        assert len(beliefs) == 1
        assert len(harness.repository.facts) == 1
        assert harness.events == []
