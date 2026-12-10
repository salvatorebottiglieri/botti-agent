"""The abduction gate: does this hypothesis, if true, explain the observation?

The model proposes a slug and the bridging rules; the engine judges. Two calls to
:class:`ConceptValidationService` decide a candidate (ADR-0028 § Decision 1): the
observation must follow *with* the hypothesis, and must not follow *without* it.
The atoms are built here, so the model never chooses what it is asked to prove.
"""

from __future__ import annotations

from collections.abc import Sequence

from cortex.memory.models import Concept, ConceptDerivation, Fact
from cortex.validation.logic_engine import fact_atom, ground_atom, sanitize_value
from cortex.validation.models import Hypothesis, HypothesisVerdict
from cortex.validation.service import ConceptValidationService

_SUBJECT = "user"
_HYPOTHESIS_PREDICATE = "hypothesis"


def _normalise(clause: str) -> str:
    """Drop all whitespace: a re-spaced clause is the same clause."""
    return "".join(clause.split())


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
        the background alone explains nothing, and storing it would record a
        guess the observation never asked for.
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
        concept = Concept(
            symbolic_repr=slug,
            natural_lang_repr=hypothesis.natural_lang_repr,
            derivation_method="abduction",
        )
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
