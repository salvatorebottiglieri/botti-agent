"""The numeric kernel: cells, factors and variable elimination. NumPy only.

Six nodes and a 480-cell joint do not justify `scipy` + `pgmpy` (ADR-0026), so
the kernel is here: discrete factors as `(vars, table)`, multiplication by
broadcast on named axes, elimination by `sum` on one axis. Correctness is not
argued, it is pinned by `tests/memory/inference/test_network.py`, which compares
`posterior()` to a brute-force enumeration of the joint written independently.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray

from .models import CPTRow, NodeSpec
from .structure import cell_prior

CellKey = tuple[str, str]
# (vars, table): vars[0] is the node, the rest its parents in declared order.
Factor = tuple[tuple[str, ...], NDArray[np.float64]]


def resolve_cells(
    nodes: Mapping[str, NodeSpec],
    rows: Mapping[CellKey, CPTRow],
    *,
    threshold: int,
) -> dict[CellKey, NDArray[np.float64]]:
    """The effective table for every cell of the structure.

    A row is invisible below `threshold` observations: the cell is then exactly
    its hand-written prior, so sparse data cannot produce a confident answer.
    """
    cells: dict[CellKey, NDArray[np.float64]] = {}
    for node in nodes.values():
        parent_values = (nodes[parent].values for parent in node.parents)
        for values in itertools.product(*parent_values):
            key = (node.name, "|".join(values))
            row = rows.get(key)
            # `samples_seen > 0` too: an all-zero row has no observations at all and
            # must fall back rather than divide by zero, whatever the threshold.
            if row is not None and row.samples_seen >= threshold and row.samples_seen > 0:
                cell = _learned_cell(key, node, row)
            else:
                cell = np.asarray(cell_prior(*key), dtype=np.float64)
            cells[key] = _validated_cell(key, node, cell)
    return cells


def _learned_cell(key: CellKey, node: NodeSpec, row: CPTRow) -> NDArray[np.float64]:
    """`counts / sum(counts)` over the node's declared value order."""
    unknown = set(row.counts) - set(node.values)
    if unknown:
        raise ValueError(f"cell {key} counts unknown states: {sorted(unknown)}")
    counts = np.array([row.counts.get(value, 0) for value in node.values], dtype=np.float64)
    return counts / counts.sum()


def _validated_cell(key: CellKey, node: NodeSpec, cell: NDArray[np.float64]) -> NDArray[np.float64]:
    """Reject a cell that cannot be a distribution, naming the cell."""
    probabilities = np.asarray(cell, dtype=np.float64)
    if probabilities.shape != (len(node.values),):
        raise ValueError(f"cell {key} has {probabilities.shape} entries, want {len(node.values)}")
    if not np.all(np.isfinite(probabilities)):
        raise ValueError(f"cell {key} has a non-finite probability")
    if np.any(probabilities < 0.0):
        raise ValueError(f"cell {key} has a negative probability")
    return probabilities


class DiscreteBayesNet:
    """A discrete Bayesian network over the structure, queried by variable elimination."""

    def __init__(
        self, nodes: Mapping[str, NodeSpec], cells: Mapping[CellKey, NDArray[np.float64]]
    ) -> None:
        self._nodes = dict(nodes)
        self._cells = dict(cells)

    def posterior(self, query: str, evidence: Mapping[str, str]) -> dict[str, float]:
        """P(query | evidence), normalised over the query's values."""
        spec = self._spec(query)
        for name, value in evidence.items():
            if value not in self._spec(name).values:
                raise ValueError(
                    f"{name!r} has no value {value!r}; want one of {self._spec(name).values}"
                )
        if query in evidence:
            # The answer to "what is X given X = x" is the point mass at x, not a
            # division: the elimination below would be conditioning on the query.
            return {value: float(value == evidence[query]) for value in spec.values}

        factors: list[Factor] = []
        for node in self._nodes.values():
            clamped = self._clamped(self._factor(node), evidence)
            if clamped is not None:
                factors.append(clamped)

        for name in self._nodes:
            if name == query or name in evidence:
                continue
            involved = [factor for factor in factors if name in factor[0]]
            if not involved:
                continue
            factors = [factor for factor in factors if name not in factor[0]]
            factors.append(self._sum_out(self._multiply(involved), name))

        joint = self._multiply(factors)
        distribution = self._over(joint, query)
        total = float(distribution.sum())
        if total <= 0.0:
            raise ValueError(f"the evidence has zero probability: {dict(evidence)}")
        return {
            value: float(probability / total)
            for value, probability in zip(spec.values, distribution, strict=True)
        }

    def _spec(self, name: str) -> NodeSpec:
        try:
            return self._nodes[name]
        except KeyError:
            raise ValueError(f"unknown node {name!r}") from None

    def _factor(self, node: NodeSpec) -> Factor:
        """The full CPT of `node`: axis 0 the node, then its parents in declared order."""
        parent_sizes = [len(self._nodes[parent].values) for parent in node.parents]
        cells = []
        for index in itertools.product(*(range(size) for size in parent_sizes)):
            parent_state = "|".join(
                self._nodes[parent].values[position]
                for parent, position in zip(node.parents, index, strict=True)
            )
            cells.append(self._cells[(node.name, parent_state)])
        # Parent combinations come in product order, which is the table's row-major
        # order, so stacking them and moving the node axis first lands every cell right.
        stacked = np.array(cells, dtype=np.float64)
        table = np.moveaxis(stacked.reshape(*parent_sizes, len(node.values)), -1, 0)
        return (node.name, *node.parents), np.asarray(table, dtype=np.float64)

    def _clamped(self, factor: Factor, evidence: Mapping[str, str]) -> Factor | None:
        """Index the observed axes away; `None` once the factor is a constant.

        A constant factor cancels in the normalisation, so dropping it is exact.
        """
        names, table = factor
        if not any(name in evidence for name in names):
            return factor
        index = tuple(
            self._nodes[name].values.index(evidence[name]) if name in evidence else slice(None)
            for name in names
        )
        remaining = tuple(name for name in names if name not in evidence)
        if not remaining:
            return None
        return remaining, np.asarray(table[index], dtype=np.float64)

    def _sum_out(self, factor: Factor, name: str) -> Factor:
        """Sum one variable away: the marginalisation of an unobserved node."""
        names, table = factor
        axis = names.index(name)
        return tuple(other for other in names if other != name), np.asarray(
            table.sum(axis=axis), dtype=np.float64
        )

    def _multiply(self, factors: Sequence[Factor]) -> Factor:
        """The pointwise product of factors, broadcast on their shared named axes."""
        if not factors:
            raise ValueError("cannot multiply an empty list of factors")
        names: list[str] = []
        for factor_names, _ in factors:
            names.extend(name for name in factor_names if name not in names)
        product = np.ones(tuple(len(self._nodes[name].values) for name in names), dtype=np.float64)
        for factor_names, table in factors:
            positions = [names.index(name) for name in factor_names]
            shape = [1] * len(names)
            for name, position in zip(factor_names, positions, strict=True):
                shape[position] = len(self._nodes[name].values)
            # Transpose into `names` order, then pad the absent axes with 1s.
            aligned = np.transpose(table, np.argsort(positions)).reshape(shape)
            product = product * aligned
        return tuple(names), np.asarray(product, dtype=np.float64)

    def _over(self, factor: Factor, query: str) -> NDArray[np.float64]:
        """Reduce a joint factor to the query's axis."""
        names, table = factor
        if query not in names:
            raise ValueError(f"the query {query!r} is not in the joint")
        axes = tuple(position for position, name in enumerate(names) if name != query)
        return np.asarray(table.sum(axis=axes), dtype=np.float64)
