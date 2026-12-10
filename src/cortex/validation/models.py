"""Validation result models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from cortex.memory.models import Concept, Fact


@dataclass
class ValidationResult:
    """The outcome of checking a concept derivation against the loaded facts."""

    valid: bool
    conflicting_facts: list[Fact] = field(default_factory=list)
    suggested_fix: str | None = None


DerivationStatus = Literal["valid", "rejected"]


@dataclass(frozen=True)
class Hypothesis:
    """A candidate explanation the model proposes and the engine must judge.

    ``proof_chain`` holds only the bridging rules (clauses with a body): the
    model never names the conclusion or its own hypothesis atom.
    """

    symbolic_repr: str
    natural_lang_repr: str
    proof_chain: tuple[str, ...] = ()


@dataclass(frozen=True)
class HypothesisVerdict:
    """The abduction gate's answer: the accepted chain, or why the candidate fell."""

    accepted: bool
    proof_chain: tuple[str, ...] = ()
    reason: str | None = None


@dataclass
class DerivationOutcome:
    """The outcome of a derivation attempt, including any LLM revisions."""

    status: DerivationStatus
    concept: Concept | None = None
    rejection_reason: str | None = None
    attempts: int = 0
