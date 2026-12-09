"""PostgreSQL storage for the network's learnable cells.

Two statements and two refusals. `bn_cpts` may name only a node in
`structure.LEARNABLE_NODES` — the child and every parent observed — because a
learned diagnostic cell would be the model counting its own posterior (invariant
3). The increment is one UPSERT, never a read-modify-write in Python, so a retry
cannot lose a count; `samples_seen` is derived from the counts at read time
(ADR-0026 § Decision 4).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from cortex.db.session import DbSession
from cortex.memory.inference.models import CPTRow, NodeSpec
from cortex.memory.inference.network import CellKey
from cortex.memory.inference.structure import LEARNABLE_NODES, NODES, PRIOR_CELLS

_SELECT = "SELECT node, parent_state, counts FROM bn_cpts ORDER BY node, parent_state"

# One statement: insert the first count, or add one to the existing cell. A read
# in Python followed by a write would lose an increment under a concurrent retry.
_OBSERVE = """
    INSERT INTO bn_cpts (node, parent_state, counts)
    VALUES ($1, $2, jsonb_build_object($3::text, 1))
    ON CONFLICT (node, parent_state) DO UPDATE
    SET counts = jsonb_set(
            bn_cpts.counts,
            ARRAY[$3::text],
            to_jsonb(COALESCE((bn_cpts.counts ->> $3::text)::int, 0) + 1)
        ),
        updated_at = NOW()
"""


class CPTStore(Protocol):
    """The seam the inference service sees: read every cell, count one."""

    async def load(self) -> dict[CellKey, CPTRow]: ...

    async def observe(self, node: str, parent_state: str, child: str) -> None: ...


class PostgresCPTStore:
    """CPT storage over an injectable session factory, defaulting to the pooled DB."""

    def __init__(
        self, session_factory: Callable[[], AbstractAsyncContextManager[Any]] = DbSession
    ) -> None:
        self._session_factory = session_factory

    async def load(self) -> dict[CellKey, CPTRow]:
        """Every stored cell, keyed `(node, parent_state)`.

        Raises `ValueError` naming the row for a cell this store should never have
        written: a non-learnable node, or a child state the node does not have.
        """
        async with self._session_factory() as db:
            stored = await db.fetch(_SELECT)
        rows: dict[CellKey, CPTRow] = {}
        for row in stored:
            node, parent_state = row["node"], row["parent_state"]
            counts = _decoded(row["counts"])
            _guard_node(node, f"row {node!r}/{parent_state!r}")
            spec = NODES[node]
            unknown = set(counts) - set(spec.values)
            if unknown:
                raise ValueError(
                    f"row {node!r}/{parent_state!r} counts unknown states: {sorted(unknown)}"
                )
            rows[(node, parent_state)] = CPTRow(node=node, parent_state=parent_state, counts=counts)
        return rows

    async def observe(self, node: str, parent_state: str, child: str) -> None:
        """Increment one cell's count for `child`, atomically.

        Every refusal is made before a connection is taken: `user_state` cannot
        reach the table even if a caller asks for it.
        """
        spec = _guard_node(node)
        _guard_value(node, spec, child)
        if parent_state not in {state for name, state in PRIOR_CELLS if name == node}:
            raise ValueError(
                f"{node!r} has no cell for parent state {parent_state!r}; "
                f"want one of {sorted(state for name, state in PRIOR_CELLS if name == node)}"
            )
        async with self._session_factory() as db:
            await db.execute(_OBSERVE, node, parent_state, child)


def _guard_node(node: str, subject: str | None = None) -> NodeSpec:
    """Refuse a node that may not be learned, naming it (invariant 3)."""
    if node not in LEARNABLE_NODES or node not in NODES:
        raise ValueError(
            f"{subject or node!r} names node {node!r}, which is not learnable; "
            f"only {sorted(LEARNABLE_NODES)} may be counted"
        )
    return NODES[node]


def _guard_value(node: str, spec: NodeSpec, child: str) -> None:
    """Refuse a child state outside the node's declared values."""
    if child not in spec.values:
        raise ValueError(f"{node!r} has no value {child!r}; want one of {spec.values}")


def _decoded(counts: Any) -> dict[str, int]:
    """`counts` as a dict: the pool sets a jsonb codec, a raw connection may not."""
    if isinstance(counts, str):
        return dict(json.loads(counts))
    return dict(counts)
