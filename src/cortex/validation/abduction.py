"""Abduction: the model proposes an explanation, the engine judges it.

The model proposes a slug and the bridging rules; the engine judges. Two calls to
:class:`ConceptValidationService` decide a candidate (ADR-0028 § Decision 1): the
observation must follow *with* the hypothesis, and must not follow *without* it.
The atoms are built here, so the model never chooses what it is asked to prove.
:class:`AbductionService` is the one orchestration: prompt, parse, judge, and a
write only for the survivor (ADR-0028 § Decision 2).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

from cortex.events.emitter import EventEmitter
from cortex.events.types import EventTypes
from cortex.llm.models import ChatMessage, Role
from cortex.memory.models import Concept, ConceptDerivation, Fact, FactMutability, FactType
from cortex.validation.logic_engine import fact_atom, ground_atom, sanitize_value
from cortex.validation.models import Hypothesis, HypothesisVerdict
from cortex.validation.service import ConceptValidationService

if TYPE_CHECKING:
    from cortex.llm.base import LLMClient
    from cortex.memory.fact_store import FactStore
    from cortex.memory.inference import ContextPosterior
    from cortex.memory.interfaces import ConceptRepository, FactRepository

logger = logging.getLogger(__name__)

_SUBJECT = "user"
_HYPOTHESIS_PREDICATE = "hypothesis"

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

MAX_HYPOTHESES: Final = 3
"""The most candidates one response may contribute: the gate runs twice each."""

MAX_CONTEXT_FACTS: Final = 20
"""The most background facts the prompt carries, so the prompt stays short."""

MAX_CLAUSES: Final = 20
"""Mirrors the engine's own cap (``logic_engine._MAX_CLAUSES``); a longer chain is cut."""

_SYSTEM_PROMPT = f"""You propose explanations for an observation Cortex cannot yet account for.

Answer with strict JSON and nothing else:
{{"hypotheses": [{{"symbolic_repr": "...", "natural_lang_repr": "...", "proof_chain": ["..."]}}]}}

Rules:
- At most {MAX_HYPOTHESES} hypotheses.
- symbolic_repr is the belief's identity, in the fact-extraction convention `entity.attribute`
  (for example `user.sick`). It is the dedupe key for later confirmation, so it must name the
  hypothesis, not the observation.
- proof_chain is a non-empty list of Datalog rules. Each rule's body must name exactly
  hypothesis('user', <the same symbolic_repr>), and its head must make the observation follow.
- The hypothesis must not be a restatement of the observation: it explains it, it does not repeat it.
- Send no confidence: the stored belief's confidence is not yours to set."""


def _normalise(clause: str) -> str:
    """Drop all whitespace: a re-spaced clause is the same clause."""
    return "".join(clause.split())


def _strip_markdown_fence(text: str) -> str:
    """Drop a surrounding ``` fence: providers wrap their JSON in one."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    return text


def _describe(fact: Fact) -> str:
    """One fact as the prompt carries it: its symbolic and natural forms."""
    return f"{fact.symbolic_repr} — {fact.natural_lang_repr}"


def abduction_prompt(
    observation: Fact,
    *,
    background: Sequence[Fact],
    posterior: ContextPosterior | None,
) -> list[ChatMessage]:
    """The messages the model sees: the contract, the observation, the context.

    The background is exactly what the caller injected — the observation is the
    puzzle, not a premise, so it is never repeated — and a posterior is one line
    or no line at all. Pure: no store is read.
    """
    lines = [f"Observation: {_describe(observation)}"]
    if posterior is not None:
        lines.append(f"Inferred state: {posterior.state.value} (P={posterior.confidence:.2f})")

    context = [
        _describe(fact)
        for fact in background
        if fact.id != observation.id
    ][:MAX_CONTEXT_FACTS]
    if context:
        lines.append("Known facts:")
        lines.extend(f"- {line}" for line in context)

    return [
        ChatMessage(role=Role.SYSTEM, content=_SYSTEM_PROMPT),
        ChatMessage(role=Role.USER, content="\n".join(lines)),
    ]


def _parse_hypothesis(item: object) -> Hypothesis | None:
    """One response item as a Hypothesis, or None when it is unusable."""
    if not isinstance(item, dict):
        return None
    symbolic_repr = item.get("symbolic_repr")
    natural_lang_repr = item.get("natural_lang_repr")
    raw_chain = item.get("proof_chain")
    if not isinstance(symbolic_repr, str) or not symbolic_repr.strip():
        return None
    if not isinstance(natural_lang_repr, str) or not natural_lang_repr.strip():
        return None
    if not isinstance(raw_chain, list) or not raw_chain:
        return None
    if not all(isinstance(clause, str) for clause in raw_chain):
        return None
    return Hypothesis(
        symbolic_repr=symbolic_repr.strip(),
        natural_lang_repr=natural_lang_repr.strip(),
        proof_chain=tuple(raw_chain[:MAX_CLAUSES]),
    )


def parse_hypotheses(content: str | None) -> list[Hypothesis]:
    """The model's answer as candidates: strict JSON, capped, never an exception.

    Only ``{"hypotheses": [...]}`` is accepted; a fenced body is unwrapped, an
    unusable item is skipped, the list is cut to ``MAX_HYPOTHESES`` and each
    chain to ``MAX_CLAUSES``. Anything else — ``None``, junk, a wrong shape, a
    decoder that raises — is no candidates.
    """
    if not content:
        return []
    try:
        data = json.loads(_strip_markdown_fence(content))
    except Exception:  # a body that cannot be decoded is no candidates
        return []
    if not isinstance(data, dict):
        return []
    raw_hypotheses = data.get("hypotheses")
    if not isinstance(raw_hypotheses, list):
        return []

    hypotheses: list[Hypothesis] = []
    for item in raw_hypotheses:
        hypothesis = _parse_hypothesis(item)
        if hypothesis is None:
            continue
        hypotheses.append(hypothesis)
        if len(hypotheses) == MAX_HYPOTHESES:
            break
    return hypotheses


class AbductionGate:
    """Judges one candidate explanation against the logic engine's own derivation."""

    def __init__(self, validation_service: ConceptValidationService) -> None:
        self._validation_service = validation_service

    def judge(
        self,
        observation: Fact,
        hypothesis: Hypothesis,
        *,
        background: Sequence[Fact] = (),
    ) -> HypothesisVerdict:
        """Accept a hypothesis only when it entails the observation and is necessary.

        Entailment is ``validate(with the hypothesis)``; necessity is the
        negation of ``validate(without it)`` — a bridging rule that fires from
        the background alone explains nothing, and storing it would record an
        abduced belief the observation never asked for.
        """
        observation_atom = fact_atom(observation)
        if observation_atom is None:
            return HypothesisVerdict(
                accepted=False,
                reason=(
                    f"The observation {observation.symbolic_repr!r} is not a ground "
                    "atom, so no hypothesis can entail it."
                ),
            )

        slug = sanitize_value(hypothesis.symbolic_repr)
        if not slug:
            return HypothesisVerdict(
                accepted=False,
                reason=(
                    f"The hypothesis {hypothesis.symbolic_repr!r} has no usable "
                    "symbolic representation."
                ),
            )
        try:
            hypothesis_atom = ground_atom(_HYPOTHESIS_PREDICATE, _SUBJECT, slug)
        except ValueError as exc:
            return HypothesisVerdict(
                accepted=False,
                reason=f"The hypothesis atom cannot be built: {exc}",
            )

        # A model that restates its own hypothesis fact as a clause would load it
        # as an axiom and prove the hypothesis with itself: drop those clauses.
        supporting = [
            clause
            for clause in hypothesis.proof_chain
            if _normalise(clause) != _normalise(hypothesis_atom)
        ]
        # The engine reads only the proof chain, never the concept's own fields.
        concept = Concept()
        with_hypothesis = [*supporting, hypothesis_atom, observation_atom]
        without_hypothesis = [*supporting, observation_atom]

        # The observation is the puzzle, not a premise: loaded as an axiom it
        # answers the without-hypothesis call by itself, and every hypothesis
        # would be rejected as redundant.
        self._validation_service.load_facts(
            [fact for fact in background if fact.id != observation.id]
        )

        verdict = self._validation_service.validate(
            ConceptDerivation(concept=concept, proof_chain=with_hypothesis)
        )
        if not verdict.valid:
            return HypothesisVerdict(accepted=False, reason=verdict.suggested_fix)

        without = self._validation_service.validate(
            ConceptDerivation(concept=concept, proof_chain=without_hypothesis)
        )
        if without.valid:
            return HypothesisVerdict(
                accepted=False,
                reason=(
                    f"Redundant hypothesis: {observation_atom} already follows from "
                    f"the supporting rules and the background without {hypothesis_atom}."
                ),
            )

        return HypothesisVerdict(accepted=True, proof_chain=tuple(with_hypothesis))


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
