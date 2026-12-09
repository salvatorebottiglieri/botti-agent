"""Sparse data is invisible: below the threshold a cell is exactly its prior (invariant 2).

The law is asserted with `==`, not a tolerance: `resolve_cells` either takes the
stored row or takes the hand-written prior, and there is no interpolation in
between. The 19-count row and the absent row must produce the *same* floats, so a
future "small blend" cannot pass this file by being nearly right.
"""

from __future__ import annotations

import numpy as np
import pytest

from cortex.memory.inference import structure
from cortex.memory.inference.constants import SAMPLE_THRESHOLD
from cortex.memory.inference.models import CPTRow
from cortex.memory.inference.network import CellKey, DiscreteBayesNet, resolve_cells

# `location | part_of_day, day_type`; its prior is (0.45, 0.40, 0.15), so a
# one-sided count row is visibly different from the prior once it is visible.
KEY: CellKey = ("location", "day|weekday")
EVIDENCE = {"part_of_day": "day", "day_type": "weekday", "calendar": "free"}


def _row(counts: dict[str, int], key: CellKey = KEY) -> CPTRow:
    return CPTRow(node=key[0], parent_state=key[1], counts=counts)


def _cells(rows: dict[CellKey, CPTRow]) -> dict[CellKey, np.ndarray]:
    return resolve_cells(structure.NODES, rows, threshold=SAMPLE_THRESHOLD)


def _posterior(rows: dict[CellKey, CPTRow]) -> dict[str, float]:
    net = DiscreteBayesNet(structure.NODES, _cells(rows))
    return net.posterior("user_state", EVIDENCE)


def test_the_threshold_is_the_specs_twenty() -> None:
    """The boundary below is only meaningful if the constant is the documented one."""
    assert SAMPLE_THRESHOLD == 20


def test_nineteen_counts_are_indistinguishable_from_no_row_at_all() -> None:
    """19 samples leave the cell exactly at its prior — the sparse-data law."""
    sparse = _cells({KEY: _row({"home": 19})})
    absent = _cells({})
    assert np.array_equal(sparse[KEY], absent[KEY])
    assert np.array_equal(sparse[KEY], np.asarray(structure.cell_prior(*KEY)))
    # The posterior is the observable the rule exists for, so pin it too, exactly.
    assert _posterior({KEY: _row({"home": 19})}) == _posterior({})


def test_twenty_counts_move_the_posterior() -> None:
    """At the threshold the same row becomes visible and the answer changes."""
    learned = _cells({KEY: _row({"home": 20})})
    absent = _cells({})
    assert not np.array_equal(learned[KEY], absent[KEY])
    assert np.array_equal(learned[KEY], np.asarray([1.0, 0.0, 0.0]))
    assert _posterior({KEY: _row({"home": 20})}) != _posterior({})


def test_an_all_zero_row_falls_back_and_does_not_divide_by_zero() -> None:
    """A row with no observations has no distribution; the prior answers instead."""
    cells = _cells({KEY: _row({"home": 0, "work": 0, "outside": 0})})
    assert np.array_equal(cells[KEY], np.asarray(structure.cell_prior(*KEY)))
    assert _posterior({KEY: _row({"home": 0})}) == _posterior({})


def test_the_declared_value_order_decides_the_axis_not_the_dict_order() -> None:
    """`counts` is read through `NodeSpec.values`, so insertion order is irrelevant."""
    forward = _cells({KEY: _row({"home": 5, "work": 15})})
    reversed_order = _cells({KEY: _row({"work": 15, "home": 5})})
    assert np.array_equal(forward[KEY], reversed_order[KEY])
    # home, work, outside — a single stored value lands on its declared index.
    assert np.array_equal(_cells({KEY: _row({"work": 20})})[KEY], np.asarray([0.0, 1.0, 0.0]))


def test_every_cell_of_the_structure_resolves_and_no_others() -> None:
    """`resolve_cells` covers exactly the structure: no hole, no invented cell."""
    cells = _cells({})
    assert len(cells) == len(structure.PRIOR_CELLS)
    assert set(cells) == set(structure.PRIOR_CELLS)


@pytest.mark.parametrize("counts", [{"home": 19}, {"work": 19}, {"outside": 19}])
def test_below_the_threshold_no_single_value_cell_leaks(counts: dict[str, int]) -> None:
    """The law holds for every child state, not only the first one tested."""
    assert np.array_equal(_cells({KEY: _row(counts)})[KEY], _cells({})[KEY])
