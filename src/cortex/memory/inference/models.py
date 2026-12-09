"""Data models for latent-context inference."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ContextState(StrEnum):
    """The latent state the network infers."""

    WORKING = "working"
    COMMUTING = "commuting"
    RESTING = "resting"
    SOCIALISING = "socialising"
    SLEEPING = "sleeping"


@dataclass(frozen=True)
class NodeSpec:
    """One node of the hand-crafted DAG."""

    name: str
    values: tuple[str, ...]
    parents: tuple[str, ...] = ()


@dataclass(frozen=True)
class CPTRow:
    """One stored cell: the Dirichlet counts of a node given its parents.

    The node and its parent state are the key the row is reached by, not fields of
    the row: `samples_seen` and the derived distribution are all it carries.
    """

    counts: dict[str, int]

    @property
    def samples_seen(self) -> int:
        """The observations behind the cell; the threshold compares against it."""
        return sum(self.counts.values())


@dataclass(frozen=True)
class EvidenceBundle:
    """The observed node states; a node absent from `values` is unobserved."""

    values: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ContextPosterior:
    """The posterior over the latent state, with the evidence it came from."""

    state: ContextState
    distribution: dict[ContextState, float]
    evidence: dict[str, str] = field(default_factory=dict)
    samples: dict[str, int] = field(default_factory=dict)

    @property
    def confidence(self) -> float:
        """P(state) of the winning state."""
        return self.distribution[self.state]

    def to_payload(self) -> dict[str, Any]:
        """The fact payload and event contract, as plain JSON-ready data."""
        return {
            "state": self.state.value,
            "distribution": {state.value: p for state, p in self.distribution.items()},
            "evidence": dict(self.evidence),
            "samples": dict(self.samples),
        }
