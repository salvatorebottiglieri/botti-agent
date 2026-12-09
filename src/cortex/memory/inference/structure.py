"""The hand-crafted DAG, as data: nodes, prior cells, the frozen latent prior.

The structure is the designer's claim, not a learned object (ADR-0026). Only the
generative cells (`location`, `activity`) are ever learned; `user_state` is the
diagnostic layer and is never counted, because nothing in v1 labels the latent
state. Keys are `(node, parent_state)`, where `parent_state` is the parents'
values joined by `|` in the order declared on the `NodeSpec` (`""` for a root).
"""

from __future__ import annotations

from collections.abc import Mapping

from .models import ContextState, NodeSpec

NodeKey = tuple[str, str]

NODES: dict[str, NodeSpec] = {
    "part_of_day": NodeSpec("part_of_day", ("day", "night")),
    "day_type": NodeSpec("day_type", ("weekday", "weekend")),
    "calendar": NodeSpec("calendar", ("free", "meeting")),
    "location": NodeSpec("location", ("home", "work", "outside"), ("part_of_day", "day_type")),
    "activity": NodeSpec(
        "activity", ("idle", "focused", "active", "leisure"), ("location", "part_of_day")
    ),
    "user_state": NodeSpec(
        "user_state",
        tuple(state.value for state in ContextState),
        ("location", "part_of_day", "calendar"),
    ),
}

LATENT = "user_state"

# Every cell of the structure: one distribution per (node, parent_state).
PRIOR_CELLS: dict[NodeKey, tuple[float, ...]] = {
    # part_of_day, day_type, calendar are always observed from the clock and the
    # calendar, so they have one root cell and are never learned.
    ("part_of_day", ""): (0.60, 0.40),
    # 5 days out of 7 are weekdays.
    ("day_type", ""): (0.7143, 0.2857),
    ("calendar", ""): (0.85, 0.15),
    # location | part_of_day, day_type — learned (4 cells).
    ("location", "day|weekday"): (0.45, 0.40, 0.15),
    ("location", "day|weekend"): (0.60, 0.10, 0.30),
    ("location", "night|weekday"): (0.90, 0.05, 0.05),
    ("location", "night|weekend"): (0.92, 0.02, 0.06),
    # activity | location, part_of_day — learned (6 cells).
    ("activity", "home|day"): (0.35, 0.30, 0.10, 0.25),
    ("activity", "home|night"): (0.30, 0.10, 0.05, 0.55),
    ("activity", "work|day"): (0.15, 0.70, 0.10, 0.05),
    ("activity", "work|night"): (0.40, 0.40, 0.10, 0.10),
    ("activity", "outside|day"): (0.20, 0.10, 0.50, 0.20),
    ("activity", "outside|night"): (0.25, 0.05, 0.30, 0.40),
    # user_state | location, part_of_day, calendar — hand-written, never learned (12 cells).
    # Values in ContextState order: working, commuting, resting, socialising, sleeping.
    ("user_state", "home|day|free"): (0.25, 0.04, 0.36, 0.35, 0.00),
    ("user_state", "home|day|meeting"): (0.62, 0.02, 0.20, 0.16, 0.00),
    ("user_state", "home|night|free"): (0.02, 0.01, 0.22, 0.05, 0.70),
    ("user_state", "home|night|meeting"): (0.50, 0.00, 0.25, 0.10, 0.15),
    ("user_state", "work|day|free"): (0.68, 0.06, 0.11, 0.15, 0.00),
    ("user_state", "work|day|meeting"): (0.90, 0.02, 0.04, 0.04, 0.00),
    ("user_state", "work|night|free"): (0.30, 0.05, 0.40, 0.25, 0.00),
    ("user_state", "work|night|meeting"): (0.55, 0.02, 0.25, 0.18, 0.00),
    ("user_state", "outside|day|free"): (0.08, 0.44, 0.08, 0.40, 0.00),
    ("user_state", "outside|day|meeting"): (0.35, 0.40, 0.05, 0.20, 0.00),
    ("user_state", "outside|night|free"): (0.03, 0.20, 0.17, 0.50, 0.10),
    ("user_state", "outside|night|meeting"): (0.12, 0.30, 0.13, 0.35, 0.10),
}

# The cells that may be counted online: the child and every parent is observable,
# so counting them needs no label and cannot feed on the model's own posterior.
LEARNABLE_NODES: frozenset[str] = frozenset({"location", "activity"})

# The marginal over `user_state` that the cells above imply, in ContextState order.
#
# A frozen regression pin, not a computed value (a runtime marginal would compare
# the kernel to itself, and the no-evidence test would assert nothing). Obtained
# once by running the finished kernel — `DiscreteBayesNet(NODES, resolve_cells(...))`
# with no stored rows and no evidence, i.e. `posterior("user_state", {})` — and
# pasted here as literals. `tests/memory/inference/test_network.py` is what holds
# it to the structure.
LATENT_PRIOR: tuple[float, ...] = (
    0.278579902,
    0.0797229564,
    0.2179153279,
    0.1979561757,
    0.225825638,
)


def cell_prior(node: str, parent_state: str) -> tuple[float, ...]:
    """The hand-written cell of `node` for its parents' joined values.

    Raises `KeyError` naming the cell when the structure has a hole: a default
    would silently answer with a distribution nobody wrote (invariant 9).
    """
    try:
        return PRIOR_CELLS[(node, parent_state)]
    except KeyError:
        raise KeyError(f"no prior cell for {node!r} given parent state {parent_state!r}") from None


def parent_state_of(node: str, evidence: Mapping[str, str]) -> str:
    """The cell key of `node`: its parents' observed values, joined in declared order.

    Raises `KeyError` naming the parent when the evidence does not observe it, so
    a half-observed cell can never be written.
    """
    parents = NODES[node].parents
    values: list[str] = []
    for parent in parents:
        try:
            values.append(evidence[parent])
        except KeyError:
            raise KeyError(f"cannot key node {node!r}: parent {parent!r} is not observed") from None
    return "|".join(values)
