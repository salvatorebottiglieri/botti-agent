"""The one orchestration: facts + clock -> posterior, and one count per observation.

`infer` is the only place that reads the evidence facts, resolves the network's
cells, asks the kernel and takes the online Dirichlet step. It writes `bn_cpts`,
and, when the sinks are injected, one `CONTEXT` Fact and one `context.inferred`
event — the posterior is a Fact with a confidence, not a parallel store. It takes
no session — the posterior is about the user, not a conversation.

The counts are read **before** the update, so `ContextPosterior.samples` is the
evidence behind the answer that was just given, not the evidence plus this call.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from cortex.events.types import EventTypes
from cortex.memory.interfaces import FactRepository
from cortex.memory.models import Fact, FactMutability, FactType

from . import structure
from .constants import CONTEXT_SALIENCE, SAMPLE_THRESHOLD
from .evidence import build_evidence
from .models import ContextPosterior, ContextState
from .network import DiscreteBayesNet, resolve_cells
from .store import CPTStore

if TYPE_CHECKING:
    from cortex.events.emitter import EventEmitter
    from cortex.memory.fact_store import FactStore

# The evidence types, in the order they are read: one latest fact each.
_EVIDENCE_TYPES = (FactType.LOCATION, FactType.ACTIVITY, FactType.CALENDAR)

# The symbolic representation of the one posterior fact; the upsert key.
_INFERRED_SYMBOL = "context.inferred"


class ContextInferenceService:
    """Reads the evidence, infers the latent state, and counts what it observed."""

    def __init__(
        self,
        fact_repository: FactRepository,
        cpt_store: CPTStore,
        *,
        fact_store: FactStore | None = None,
        emitter: EventEmitter | None = None,
    ) -> None:
        self._fact_repository = fact_repository
        self._cpt_store = cpt_store
        self._fact_store = fact_store
        self._emitter = emitter

    async def infer(self, *, now: datetime | None = None) -> ContextPosterior:
        """`P(user_state | evidence)` at `now`, and one increment per observed cell."""
        reference = now if now is not None else datetime.now(UTC)

        facts: list[Fact] = []
        for fact_type in _EVIDENCE_TYPES:
            facts.extend(await self._fact_repository.get_by_type(fact_type, limit=1))
        bundle = build_evidence(facts, now=reference)

        rows = await self._cpt_store.load()
        cells = resolve_cells(structure.NODES, rows, threshold=SAMPLE_THRESHOLD)
        marginal = DiscreteBayesNet(structure.NODES, cells).posterior(
            structure.LATENT, bundle.values
        )
        distribution = {ContextState(value): p for value, p in marginal.items()}

        # Every learnable node whose child *and* every parent is observed, in the
        # structure's declared order: a frozenset's order is not stable across
        # processes, and the write order should be.
        counted = {
            node: structure.parent_state_of(node, bundle.values)
            for node in structure.NODES
            if node in structure.LEARNABLE_NODES
            and node in bundle.values
            and all(parent in bundle.values for parent in structure.NODES[node].parents)
        }
        posterior = ContextPosterior(
            state=_argmax(distribution),
            distribution=distribution,
            evidence=bundle.values,
            samples={
                node: rows[(node, parent_state)].samples_seen if (node, parent_state) in rows else 0
                for node, parent_state in counted.items()
            },
        )

        # The online update: the latent state is never passed to `observe` — the
        # store would refuse it, and there is no label for it anyway (invariant 3).
        for node, parent_state in counted.items():
            await self._cpt_store.observe(node, parent_state, bundle.values[node])

        if self._fact_store is not None:
            await self._fact_store.store_inferred(
                Fact(
                    type=FactType.CONTEXT,
                    # A current estimate, refreshed every step: never history.
                    mutability=FactMutability.EPHEMERAL,
                    symbolic_repr=_INFERRED_SYMBOL,
                    natural_lang_repr=(
                        f"User is probably {posterior.state.value} "
                        f"(P={posterior.confidence:.2f})"
                    ),
                    payload=posterior.to_payload(),
                    confidence=posterior.confidence,
                    layer=1,
                )
            )

        if self._emitter is not None:
            await self._emitter.emit(
                EventTypes.CONTEXT_INFERRED,
                posterior.to_payload(),
                salience=CONTEXT_SALIENCE,
            )

        # A write failure propagates: the caller degrades the dimension rather
        # than the service hiding a posterior it could not publish.
        return posterior


def _argmax(distribution: Mapping[ContextState, float]) -> ContextState:
    """The most likely state; a tie goes to the first in `ContextState`'s declared order.

    `>` rather than `>=` is the whole tie-break: the earlier declared state keeps
    the win. Taking the first item of a dict instead would let the answer depend on
    the order in which the distribution happened to be built.
    """
    winner = next(iter(ContextState))
    for state in ContextState:
        if distribution[state] > distribution[winner]:
            winner = state
    return winner
