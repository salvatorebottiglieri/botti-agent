"""Variable elimination agrees with an independent brute-force joint enumeration.

The oracle here is deliberately written from the structure alone: it enumerates
all 480 cells of the joint with `itertools.product` in plain Python. Nothing in
this file imports the elimination code's internals, so a shared bug cannot make
both answers agree.
"""

import itertools
from collections.abc import Mapping

import numpy as np
import pytest
from numpy.typing import NDArray

from cortex.memory.inference import structure
from cortex.memory.inference.models import ContextState
from cortex.memory.inference.network import CellKey, DiscreteBayesNet

LATENT_STATES = tuple(state.value for state in ContextState)


def _prior_cells() -> dict[CellKey, NDArray[np.float64]]:
    """The network's cells, built from the structure's priors only."""
    cells: dict[CellKey, NDArray[np.float64]] = {}
    for node in structure.NODES.values():
        parents = (structure.NODES[parent].values for parent in node.parents)
        for values in itertools.product(*parents):
            parent_state = "|".join(values)
            cells[(node.name, parent_state)] = np.array(
                structure.cell_prior(node.name, parent_state), dtype=np.float64
            )
    return cells


def _net() -> DiscreteBayesNet:
    return DiscreteBayesNet(structure.NODES, _prior_cells())


def _worlds() -> list[dict[str, str]]:
    """All 480 assignments of the six nodes, off a fixed declaration order."""
    names = list(structure.NODES)
    return [
        dict(zip(names, assignment, strict=True))
        for assignment in itertools.product(*(structure.NODES[n].values for n in names))
    ]


def _joint_probability(world: Mapping[str, str]) -> float:
    """P(world) as the product of the structure's cells; plain Python, no numpy."""
    probability = 1.0
    for node in structure.NODES.values():
        parent_state = "|".join(world[parent] for parent in node.parents)
        cell = structure.cell_prior(node.name, parent_state)
        probability *= cell[node.values.index(world[node.name])]
    return probability


def _brute_force(query: str, evidence: Mapping[str, str]) -> dict[str, float]:
    """P(query | evidence) by summing the enumerated joint over every world."""
    totals = {value: 0.0 for value in structure.NODES[query].values}
    enumerated = 0
    for world in _worlds():
        enumerated += 1
        if any(world[node] != value for node, value in evidence.items()):
            continue
        totals[world[query]] += _joint_probability(world)
    assert enumerated == 480, "the brute force must enumerate the whole joint"
    normaliser = sum(totals.values())
    assert normaliser > 0.0
    return {value: total / normaliser for value, total in totals.items()}


def _oracle_cases() -> list[tuple[Mapping[str, str], str]]:
    """No evidence, every single observation, three combinations, the query itself."""
    cases: list[tuple[Mapping[str, str], str]] = [(dict(), "no evidence")]
    for node in structure.NODES.values():
        for value in node.values:
            cases.append(({node.name: value}, f"single {node.name}={value}"))
    cases += [
        (
            {"location": "home", "part_of_day": "day", "calendar": "free"},
            "home, day, free",
        ),
        (
            {"location": "work", "part_of_day": "day", "calendar": "meeting"},
            "work, day, meeting",
        ),
        (
            {"location": "outside", "part_of_day": "night", "day_type": "weekend"},
            "outside, night, weekend",
        ),
        (
            {"location": "home", "part_of_day": "night", "calendar": "free"},
            "home, night, free",
        ),
        (
            {
                "location": "work",
                "part_of_day": "day",
                "calendar": "meeting",
                "activity": "focused",
            },
            "work, day, meeting, focused",
        ),
        ({"user_state": "sleeping"}, "query observed itself"),
        (
            {"user_state": "working", "location": "work", "part_of_day": "day"},
            "query observed with evidence",
        ),
    ]
    return cases


@pytest.mark.parametrize(
    ("evidence", "label"), _oracle_cases(), ids=[label for _, label in _oracle_cases()]
)
def test_posterior_equals_the_enumerated_joint(evidence: Mapping[str, str], label: str) -> None:
    """P(user_state | evidence) equals the brute-force answer, case by case."""
    posterior = _net().posterior("user_state", evidence)
    expected = _brute_force("user_state", evidence)
    assert posterior == pytest.approx(expected, abs=1e-12), label


def test_posterior_is_a_distribution_over_every_state() -> None:
    """One non-negative entry per latent state, summing to 1."""
    posterior = _net().posterior("user_state", {"location": "work", "part_of_day": "day"})
    assert list(posterior) == list(LATENT_STATES)
    assert all(probability >= 0.0 for probability in posterior.values())
    assert sum(posterior.values()) == pytest.approx(1.0, abs=1e-12)


def test_no_evidence_posterior_is_the_frozen_latent_prior() -> None:
    """With nothing observed the answer is LATENT_PRIOR, and it is not a uniform guess."""
    posterior = _net().posterior("user_state", {})
    observed = tuple(posterior[state] for state in LATENT_STATES)
    assert observed == pytest.approx(structure.LATENT_PRIOR, abs=1e-9)
    assert len(set(observed)) == len(LATENT_STATES)


@pytest.mark.parametrize(
    ("query", "evidence"),
    [
        ("user_state", {"location": "moon"}),
        ("moon", {"location": "home"}),
        ("user_state", {"moon": "full"}),
    ],
)
def test_unknown_node_or_value_raises_value_error(query: str, evidence: Mapping[str, str]) -> None:
    """A node outside the structure and a value outside a node's domain are errors."""
    with pytest.raises(ValueError):
        _net().posterior(query, evidence)
