"""The service: the one orchestration of the abduction stage.

:class:`AbductionService` is the one orchestration: prompt, parse, judge, and a
write only for the survivor (ADR-0028 § Decision 2).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

from cortex.events.emitter import EventEmitter
from cortex.events.types import EventTypes
from cortex.memory.models import Concept, Fact, FactMutability, FactType
from cortex.validation.abduction_gate import AbductionGate
from cortex.validation.abduction_prompt import abduction_prompt, parse_hypotheses
from cortex.validation.logic_engine import fact_atom, sanitize_value
from cortex.validation.models import Hypothesis, HypothesisVerdict

if TYPE_CHECKING:
    from cortex.llm.base import LLMClient
    from cortex.memory.fact_store import FactStore
    from cortex.memory.inference import ContextPosterior
    from cortex.memory.interfaces import ConceptRepository, FactRepository

logger = logging.getLogger(__name__)

ABDUCTION_PRIOR: Final = 0.4
"""The strength of the LLM's observation, handed to the evidence engine.

A hypothesis is unproven, not a fact: at 0.4 the logit update over the 0.5
prior leaves the belief just below it (≈0.45 from source ``llm``), so only real
evidence can raise it. The model's own confidence is never read — a model's
confidence in itself is not calibrated (ADR-0028 § Decision 4).
"""

ABDUCTION_SALIENCE: Final = 0.6
"""The event's salience: notable enough to surface, not an alert.

An abduced explanation changes how Cortex reads the context, so a subscriber
that prioritises by salience must see it above a routine fact write, and below
the events that report what the user actually did."""


class AbductionService:
    """The one orchestration of the stage: propose, judge, store only survivors.

    It owns no policy of its own. The prompt and the parser bound what the model
    may say, the gate decides what is true, the evidence engine owns the
    belief's confidence, and the concept repository owns the explanation. A
    failure here can cost a pass, never a write that was not judged
    (ADR-0028 § Decision 2).
    """

    def __init__(
        self,
        llm_client: LLMClient,
        *,
        fact_repository: FactRepository,
        fact_store: FactStore,
        concept_repository: ConceptRepository,
        gate: AbductionGate,
        emitter: EventEmitter | None = None,
    ) -> None:
        self._llm_client = llm_client
        self._fact_repository = fact_repository
        self._fact_store = fact_store
        self._concept_repository = concept_repository
        self._gate = gate
        self._emitter = emitter

    async def abduce(
        self,
        observation: Fact,
        *,
        background: Sequence[Fact] = (),
        posterior: ContextPosterior | None = None,
    ) -> list[Fact]:
        """The beliefs this pass stored: one per hypothesis the engine accepted.

        The order is the contract: build the atoms, ask the model, judge, then
        write the belief, the explanation and the announcement. Every step
        that can fail because of the model degrades to no candidates, so a bad
        answer is never a stored belief and never an exception; a store failure
        propagates, because half a write must be retried, not swallowed.
        """
        atom = fact_atom(observation)
        if atom is None:
            logger.warning(
                "Skipping abduction for observation %r: it is not a ground atom",
                observation.symbolic_repr,
            )
            return []

        prompt = abduction_prompt(observation, background=background, posterior=posterior)
        try:
            result = await self._llm_client.chat(prompt)
        except Exception:
            logger.warning(
                "Abduction prompt failed for observation %s; no candidates this pass",
                observation.id,
                exc_info=True,
            )
            return []

        hypotheses = parse_hypotheses(result.message.content)
        beliefs: list[Fact] = []
        for hypothesis in hypotheses:
            slug = sanitize_value(hypothesis.symbolic_repr)

            # The idempotence guard: a hypothesis that already exists as an
            # active fact was proposed (and judged) before, so re-running this
            # pass must not record evidence for its own hypothesis.
            existing = await self._fact_repository.get_by_symbolic_repr(slug)
            if existing is not None and existing.is_active():
                logger.debug("Hypothesis %r is already a belief; skipping it", slug)
                continue

            verdict = self._gate.judge(observation, hypothesis, background=background)
            if not verdict.accepted:
                logger.info(
                    "Abduction rejected hypothesis %r: %s",
                    hypothesis.symbolic_repr,
                    verdict.reason,
                )
                continue

            beliefs.append(
                await self._record_accepted(observation, atom, hypothesis, verdict)
            )
        return beliefs

    async def _record_accepted(
        self,
        observation: Fact,
        atom: str,
        hypothesis: Hypothesis,
        verdict: HypothesisVerdict,
    ) -> Fact:
        """Store one accepted candidate and announce it: belief, then explanation.

        The order is the contract: the explanation names the belief's id, and the
        event names both. A Concept write that fails leaves the belief, which is
        self-justifying through ``payload.explains``, and no event claims an
        explanation that was not stored.
        """
        slug = sanitize_value(hypothesis.symbolic_repr)

        # MUTABLE, not EPHEMERAL: the belief must outlive the day so later
        # evidence can confirm it (the evidence window for MUTABLE is 182
        # days). Its confidence is the evidence engine's, from ABDUCTION_PRIOR.
        belief = Fact(
            type=FactType.CONCEPT,
            mutability=FactMutability.MUTABLE,
            symbolic_repr=slug,
            natural_lang_repr=(
                f"{hypothesis.natural_lang_repr} "
                f"(explains: {observation.natural_lang_repr})"
            ),
            payload={
                "derivation_method": "abduction",
                "explains": {"fact_id": str(observation.id), "atom": atom},
                "proof_chain": list(verdict.proof_chain),
            },
            confidence=ABDUCTION_PRIOR,
            layer=1,
        )
        stored = await self._fact_store.add_fact(
            belief,
            source_type="llm",
            source_id=f"abduction:{observation.id}",
        )

        # The explanation is the judged chain with the two rows it names as
        # sources: retracting either retracts it through the existing cascade.
        concept = await self._concept_repository.store(
            Concept(
                symbolic_repr=slug,
                natural_lang_repr=belief.natural_lang_repr,
                derivation_method="abduction",
                proof_chain="\n".join(verdict.proof_chain),
                payload={
                    "explains": belief.payload["explains"],
                    "hypothesis_fact_id": str(stored.id),
                },
                confidence=stored.confidence,
                source_facts=[observation.id, stored.id],
                validated=True,
            )
        )

        if self._emitter is not None:
            await self._emitter.emit(
                EventTypes.CONCEPT_ABDUCED,
                {
                    "concept_id": str(concept.id),
                    "fact_id": str(stored.id),
                    "hypothesis": slug,
                    "observation_fact_id": str(observation.id),
                    "proof_chain": list(verdict.proof_chain),
                    "confidence": stored.confidence,
                    "timestamp": time.time(),
                },
                salience=ABDUCTION_SALIENCE,
            )

        return stored
