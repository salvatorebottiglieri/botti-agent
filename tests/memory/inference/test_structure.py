"""The hand-crafted structure is closed over every parent-state tuple."""

import itertools

import pytest

from cortex.memory.inference import structure


def _parent_states(node: structure.NodeSpec) -> list[str]:
    """Every parent-state key of one node, in the product of its parents' values."""
    combinations = itertools.product(*(structure.NODES[p].values for p in node.parents))
    return ["|".join(values) for values in combinations]


def test_every_cell_is_closed() -> None:
    """Every node has one cell per parent-state tuple, covering every child state."""
    checked = 0
    for node in structure.NODES.values():
        for parent_state in _parent_states(node):
            cell = structure.cell_prior(node.name, parent_state)
            assert len(cell) == len(node.values), (node.name, parent_state)
            assert all(isinstance(probability, float) for probability in cell)
            assert all(probability >= 0.0 for probability in cell), (node.name, parent_state)
            assert abs(sum(cell) - 1.0) < 1e-9, (node.name, parent_state, sum(cell))
            checked += 1
    # Literal on purpose: 3 roots + 4 location + 6 activity + 12 user_state cells.
    # A loop over an empty structure would otherwise be vacuously green.
    assert checked == 25


def test_missing_cell_raises_key_error() -> None:
    """A hole in the structure is a KeyError naming the cell, never a default."""
    with pytest.raises(KeyError, match="location"):
        structure.cell_prior("location", "day|someday")
    with pytest.raises(KeyError, match="user_state"):
        structure.cell_prior("user_state", "")


def test_learnable_nodes_are_exactly_the_fully_observable_cells() -> None:
    """A cell is learned only when the child and every parent can be observed."""
    fully_observable = {
        node.name
        for node in structure.NODES.values()
        if node.parents and structure.LATENT not in (*node.parents, node.name)
    }
    assert structure.LEARNABLE_NODES == fully_observable
    assert structure.LEARNABLE_NODES == frozenset({"location", "activity"})
    assert structure.LATENT not in structure.LEARNABLE_NODES


def test_parent_state_of_joins_in_declared_parent_order() -> None:
    """The cell key is the parents' values joined by '|' in declared order."""
    evidence = {
        "part_of_day": "day",
        "day_type": "weekend",
        "location": "home",
        "calendar": "free",
        "activity": "leisure",
        "user_state": "resting",
    }
    assert structure.parent_state_of("location", evidence) == "day|weekend"
    assert structure.parent_state_of("user_state", evidence) == "home|day|free"
    assert structure.parent_state_of("part_of_day", evidence) == ""


def test_parent_state_of_names_the_missing_parent() -> None:
    """Evidence that does not carry a parent is a KeyError naming that parent."""
    with pytest.raises(KeyError, match="day_type"):
        structure.parent_state_of("location", {"part_of_day": "day"})
