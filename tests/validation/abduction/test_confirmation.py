"""Tests for the abduced belief's life after the write (#220).

The service (#219) writes the belief through ``FactStore.add_fact`` and the
explanation through the concept repository (ADR-0028 § Decision 2). This module
pins what happens next, through the paths that already exist: a later fact with
the same ``symbolic_repr`` upserts the same row and the *evidence engine* — and
nothing else — raises its confidence; a different slug leaves it untouched;
``store_inferred`` refuses the belief; retracting it soft-deletes the belief and
invalidates the explanation through ``invalidate_from_fact``; and a refuted
belief is no longer a reason to skip a fresh candidate.

The belief is built by the real path: the real ``AbductionService`` over the real
``FactStore``, the real ``ContextProvider`` and the real in-memory
``EvidenceStore`` (through the async adapter of ``test_service.py``), with a
scripted LLM. The fakes are the ones ``test_service.py`` already uses, so the
confidence under test is the engine's own number.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from cortex.memory.context_provider import ContextProvider
from cortex.memory.evidence_store import PRIOR, update_rule
from cortex.memory.fact_store import FactStore
from cortex.memory.models import Concept, Fact, FactType
from cortex.validation import ABDUCTION_PRIOR, AbductionGate, AbductionService
from cortex.validation.logic_engine import LogicEngine, fact_atom
from cortex.validation.service import ConceptValidationService
from tests.validation.abduction.test_service import (
    HOME,
    SICK,
    FakeConceptRepository,
    ScriptedLLM,
    response,
)

if TYPE_CHECKING:
    from tests.conftest import FakeAsyncEvidenceStore, FakeFactRepository

CONFIRMING_STRENGTH = 0.9
"""The confidence a chat-extracted ``user.sick`` arrives with; the engine's input, not ours."""

ABDUCED_CONFIDENCE = update_rule(PRIOR, ABDUCTION_PRIOR, "llm")


class InvalidatingConceptRepository(FakeConceptRepository):
    """The fake concept repository, with the real invalidation cascade.

    ``invalidate_from_fact`` mirrors ``PostgresConceptRepository``:
    ``UPDATE concepts SET validated = false WHERE $1 = ANY(source_facts)`` — it
    invalidates exactly the explanations that name the fact.
    """

    def __init__(self) -> None:
        super().__init__()
        self.invalidated: list[UUID] = []

    async def invalidate_from_fact(self, fact_id: UUID) -> None:
        self.invalidated.append(fact_id)
        for concept in self.concepts:
            if fact_id in concept.source_facts:
                concept.validated = False


class Harness:
    """The service over the real store and the real provider, with the scripted model."""

    def __init__(
        self,
        *contents: str | None,
        repository: FakeFactRepository,
        evidence: FakeAsyncEvidenceStore,
    ) -> None:
        self.repository = repository
        self.evidence = evidence
        self.fact_store = FactStore(self.repository, evidence_store=self.evidence)
        self.concepts = InvalidatingConceptRepository()
        self.llm = ScriptedLLM(*contents)
        self.service = AbductionService(
            self.llm,
            fact_repository=self.repository,
            fact_store=self.fact_store,
            concept_repository=self.concepts,
            gate=AbductionGate(ConceptValidationService(LogicEngine())),
        )
        self.provider = ContextProvider(
            self.repository,
            self.fact_store,
            concept_repository=self.concepts,
        )

    def active(self, symbolic_repr: str) -> list[Fact]:
        """The active rows for one slug, straight from the store."""
        return [
            fact
            for fact in self.repository.facts.values()
            if fact.symbolic_repr == symbolic_repr and fact.is_active()
        ]


class TestConfirmation:
    """A later observation with the same slug is the only thing that raises the belief."""

    async def test_confirmation_raises_the_confidence_through_the_evidence_engine(
        self, fact_repository, evidence_store
    ):
        """Witness: the rise is exactly ``update_rule``'s answer, on the same row."""
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)
        (belief,) = await harness.service.abduce(HOME)
        before = belief.confidence

        confirming = Fact(
            type=FactType.USER_FACT,
            symbolic_repr="user.sick",
            natural_lang_repr="The user told me they are unwell",
            confidence=CONFIRMING_STRENGTH,
        )
        await harness.fact_store.add_fact(
            confirming,
            source_type="user_confirm",
            source_id="chat-1",
        )

        active = harness.active("user.sick")
        assert len(active) == 1
        (row,) = active
        assert row.id == belief.id
        assert row.confidence == update_rule(before, CONFIRMING_STRENGTH, "user_confirm")
        assert row.confidence > before

        rows = await harness.evidence.evidence_for(belief.id)
        assert [row.source_type for row in rows] == ["llm", "user_confirm"]
        assert rows[0].strength == ABDUCTION_PRIOR
        assert rows[1].strength == CONFIRMING_STRENGTH
        assert await harness.evidence.get_confidence(belief.id) == row.confidence
        # The write that raised the confidence carried none: the engine owns it.
        assert "confidence" not in harness.repository.update_keys[-1]

    async def test_a_confirmation_leaves_the_observation_in_the_explanation(
        self, fact_repository, evidence_store
    ):
        """Invariant 5: the durable justification survives a later write to the belief.

        A confirming fact replaces the belief's ``payload`` (``add_fact``'s dedup
        rule), so ``payload.explains`` is gone. The explanation — the judged proof
        chain and the two rows it names — is what keeps the observation.
        """
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)
        (belief,) = await harness.service.abduce(HOME)
        (explanation,) = harness.concepts.concepts
        judged_chain = explanation.proof_chain

        await harness.fact_store.add_fact(
            Fact(
                type=FactType.USER_FACT,
                symbolic_repr="user.sick",
                natural_lang_repr="The user told me they are unwell",
                confidence=CONFIRMING_STRENGTH,
            ),
            source_type="user_confirm",
            source_id="chat-1",
        )

        (row,) = harness.active("user.sick")
        assert row.id == belief.id
        assert "explains" not in row.payload
        assert explanation.source_facts == [HOME.id, belief.id]
        assert HOME.id in explanation.source_facts
        assert explanation.proof_chain == judged_chain
        assert explanation.proof_chain.splitlines()[-1] == fact_atom(HOME)
        assert explanation.validated is True

    async def test_a_confirmation_for_another_slug_leaves_the_belief_untouched(
        self, fact_repository, evidence_store
    ):
        """Witness: a separate row and a separate evidence log; the belief does not move."""
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)
        (belief,) = await harness.service.abduce(HOME)
        before = belief.confidence
        evidence_before = await harness.evidence.evidence_for(belief.id)

        await harness.fact_store.add_fact(
            Fact(
                type=FactType.USER_FACT,
                symbolic_repr="user.tired",
                natural_lang_repr="The user is tired",
                confidence=CONFIRMING_STRENGTH,
            ),
            source_type="user_confirm",
            source_id="chat-1",
        )

        (row,) = harness.active("user.sick")
        assert row.id == belief.id
        assert row.confidence == before
        assert await harness.evidence.evidence_for(belief.id) == evidence_before
        assert len(harness.active("user.tired")) == 1
        assert await harness.evidence.get_confidence(belief.id) == before


class TestNoSecondMechanism:
    """The confidence has one writer: ``add_fact``'s evidence path, never a bypass."""

    async def test_store_inferred_refuses_the_abduced_belief(
        self, fact_repository, evidence_store
    ):
        """Witness: a ``CONCEPT`` belief cannot be written with a supplied confidence."""
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)
        (belief,) = await harness.service.abduce(HOME)
        assert belief.type == FactType.CONCEPT
        confidence_before = belief.confidence

        with pytest.raises(ValueError):
            await harness.fact_store.store_inferred(belief)

        (row,) = harness.active("user.sick")
        assert row.confidence == confidence_before
        assert len(harness.repository.facts) == 1

    async def test_the_confidence_after_abduction_is_the_evidence_paths_number(
        self, fact_repository, evidence_store
    ):
        """Witness: one ``llm``/``ABDUCTION_PRIOR`` row, and the number it produces."""
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)
        (belief,) = await harness.service.abduce(HOME)

        assert belief.confidence == ABDUCED_CONFIDENCE
        assert belief.confidence == await harness.evidence.get_confidence(belief.id)
        (row,) = await harness.evidence.evidence_for(belief.id)
        assert row.source_type == "llm"
        assert row.strength == ABDUCTION_PRIOR


class TestRefutation:
    """Retracting the belief soft-deletes it and invalidates the explanation it backs."""

    async def test_retracting_the_belief_soft_deletes_it_and_invalidates_the_explanation(
        self, fact_repository, evidence_store
    ):
        """Witness: the belief's row is retracted and only the concepts naming it are lost."""
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)
        (belief,) = await harness.service.abduce(HOME)
        (explanation,) = harness.concepts.concepts
        assert explanation.validated is True
        assert belief.id in explanation.source_facts

        unrelated = await harness.concepts.store(
            Concept(
                symbolic_repr="concept.unrelated",
                natural_lang_repr="An explanation the belief does not back",
                derivation_method="manual",
                source_facts=[uuid4()],
                validated=True,
            )
        )

        assert await harness.provider.retract_fact(belief.id) is True

        stored = await harness.repository.get(belief.id)
        assert stored is not None
        assert stored.retracted_at is not None
        assert stored.is_active() is False
        assert harness.active("user.sick") == []
        assert harness.concepts.invalidated == [belief.id]
        assert explanation.validated is False
        assert unrelated.validated is True

    async def test_retracting_the_observation_invalidates_the_explanation_only(
        self, fact_repository, evidence_store
    ):
        """Witness: the surrender is one-sided — the belief outlives its observation.

        The belief is about the user, not about the observation: ``user.sick``
        still stands after the location that prompted it is retracted. Only the
        explanation — the chain that named the observation — is invalidated.
        """
        harness = Harness(response(SICK), repository=fact_repository, evidence=evidence_store)
        observation = await harness.fact_store.add_fact(HOME)
        (belief,) = await harness.service.abduce(observation)
        (explanation,) = harness.concepts.concepts
        assert explanation.source_facts == [observation.id, belief.id]
        assert explanation.validated is True

        assert await harness.provider.retract_fact(observation.id) is True

        assert observation.is_active() is False
        assert belief.is_active() is True
        (row,) = harness.active("user.sick")
        assert row.id == belief.id
        assert harness.concepts.invalidated == [observation.id]
        assert explanation.validated is False


class TestARefutedBeliefIsNoLongerABelief:
    """The idempotence guard reads active facts only, so retraction frees the slug."""

    async def test_a_refuted_belief_is_no_longer_a_reason_to_skip_a_new_candidate(
        self, fact_repository, evidence_store
    ):
        """Witness: after retraction the same observation can be abduced again.

        The guard asks ``get_by_symbolic_repr``, which filters
        ``retracted_at IS NULL`` (``PostgresFactRepository``); the fake mirrors
        that query, so this asserts the real behaviour and not a looser fake.
        """
        harness = Harness(
            response(SICK), response(SICK), repository=fact_repository, evidence=evidence_store
        )
        (first,) = await harness.service.abduce(HOME)
        assert await harness.provider.retract_fact(first.id) is True
        assert harness.active("user.sick") == []

        second = await harness.service.abduce(HOME)

        assert len(second) == 1
        (belief,) = second
        assert belief.symbolic_repr == "user.sick"
        assert belief.id != first.id
        assert [row.id for row in harness.active("user.sick")] == [belief.id]
        assert len(harness.concepts.concepts) == 2
        (row,) = await harness.evidence.evidence_for(belief.id)
        assert row.source_type == "llm"
        assert row.strength == ABDUCTION_PRIOR
