"""The fakes the inference tests share: one copy, so the store contract cannot drift.

`FakeFactRepository` models the one repository read `infer` may make;
`FakeCPTStore` models the table's read-then-increment upsert.
"""

from __future__ import annotations

from cortex.memory.inference.models import CPTRow
from cortex.memory.inference.network import CellKey
from cortex.memory.models import Fact, FactType


class FakeFactRepository:
    """A hand-written repository: `get_by_type` is the only method `infer` may call."""

    def __init__(self, facts: list[Fact] | None = None) -> None:
        self._facts = list(facts or [])
        self.calls: list[tuple[FactType, int]] = []

    async def get_by_type(
        self, fact_type: FactType, *, limit: int = 50, active_only: bool = True
    ) -> list[Fact]:
        self.calls.append((fact_type, limit))
        return [fact for fact in self._facts if fact.type == fact_type][:limit]


class FakeCPTStore:
    """An in-memory CPT store: the same read-then-increment contract as the table."""

    def __init__(self, rows: dict[CellKey, CPTRow] | None = None) -> None:
        self.rows = dict(rows or {})
        self.load_calls = 0
        self.observed: list[tuple[str, str, str]] = []

    async def load(self) -> dict[CellKey, CPTRow]:
        self.load_calls += 1
        return dict(self.rows)

    async def observe(self, node: str, parent_state: str, child: str) -> None:
        self.observed.append((node, parent_state, child))
        previous = self.rows.get((node, parent_state))
        counts = dict(previous.counts) if previous is not None else {}
        counts[child] = counts.get(child, 0) + 1
        self.rows[(node, parent_state)] = CPTRow(counts=counts)
