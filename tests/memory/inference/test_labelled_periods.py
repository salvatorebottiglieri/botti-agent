"""The two labelled periods, end to end through the service (spec invariant 9).

Acceptance criterion 2 of `docs/specs/bayesian-context.md`: a night at home with
an idle activity ranks `sleeping` first, and a weekday at work in a meeting ranks
`working` first. The facts are real `Fact` objects and the bundle is the one the
service builds — a hand-made `EvidenceBundle` would test the table and skip the
mapping that a regression is most likely to break.

Each period pins its first *two* states and their probabilities, so an edit that
flips the order or squeezes the gap is visible, and asserts the winner is above
0.5 so "first" cannot mean "barely first".
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from cortex.memory.inference import structure
from cortex.memory.inference.models import ContextPosterior, ContextState, CPTRow
from cortex.memory.inference.network import CellKey
from cortex.memory.inference.service import ContextInferenceService
from cortex.memory.models import Fact, FactType

# A Wednesday, 03:00 UTC — night, weekday.
NIGHT = datetime(2024, 5, 15, 3, 0, tzinfo=UTC)
# The same Wednesday, 10:00 UTC — day, weekday.
MORNING = datetime(2024, 5, 15, 10, 0, tzinfo=UTC)

_ORDER = {state: index for index, state in enumerate(ContextState)}


class FakeFactRepository:
    """A hand-written repository: `get_by_type` is the only method `infer` may call."""

    def __init__(self, facts: list[Fact]) -> None:
        self._facts = list(facts)

    async def get_by_type(
        self, fact_type: FactType, *, limit: int = 50, active_only: bool = True
    ) -> list[Fact]:
        return [fact for fact in self._facts if fact.type == fact_type][:limit]


class FakeCPTStore:
    """An empty store: the periods are a test of the table, not of learning."""

    def __init__(self) -> None:
        self.rows: dict[CellKey, CPTRow] = {}

    async def load(self) -> dict[CellKey, CPTRow]:
        return dict(self.rows)

    async def observe(self, node: str, parent_state: str, child: str) -> None:
        previous = self.rows.get((node, parent_state))
        counts = dict(previous.counts) if previous is not None else {}
        counts[child] = counts.get(child, 0) + 1
        self.rows[(node, parent_state)] = CPTRow(
            node=node, parent_state=parent_state, counts=counts
        )


def _fact(fact_type: FactType, symbolic_repr: str, **payload: object) -> Fact:
    return Fact(
        id=uuid.uuid4(),
        type=fact_type,
        symbolic_repr=symbolic_repr,
        payload=dict(payload),
        created_at=NIGHT,
    )


def _ranked(posterior: ContextPosterior) -> list[tuple[ContextState, float]]:
    """The distribution, most likely first; ties by the `ContextState` declared order."""
    return sorted(
        posterior.distribution.items(), key=lambda item: (-item[1], _ORDER[item[0]])
    )


async def _infer(facts: list[Fact], *, now: datetime) -> ContextPosterior:
    return await ContextInferenceService(FakeFactRepository(facts), FakeCPTStore()).infer(
        now=now
    )


async def test_a_night_at_home_with_an_idle_activity_is_sleeping() -> None:
    """The `("home", "night", "free")` row: sleeping first, resting second."""
    facts = [
        _fact(FactType.LOCATION, "location.home", place="home"),
        _fact(FactType.ACTIVITY, "activity.idle"),
    ]
    posterior = await _infer(facts, now=NIGHT)

    assert posterior.evidence == {
        "part_of_day": "night",
        "day_type": "weekday",
        "calendar": "free",
        "location": "home",
        "activity": "idle",
    }
    assert structure.parent_state_of(structure.LATENT, posterior.evidence) == "home|night|free"
    ranked = _ranked(posterior)
    assert ranked[0][0] is ContextState.SLEEPING
    assert ranked[0][1] == pytest.approx(0.70)
    assert ranked[1][0] is ContextState.RESTING
    assert ranked[1][1] == pytest.approx(0.22)
    assert posterior.state is ContextState.SLEEPING
    assert posterior.confidence == pytest.approx(0.70)
    assert posterior.confidence > 0.5


async def test_a_weekday_at_work_in_a_meeting_is_working() -> None:
    """The `("work", "day", "meeting")` row: working first, resting second.

    Resting and socialising are both 0.04 in that row; the ranking resolves the
    tie by the declared order, which is the same tie-break the service uses.
    """
    facts = [
        _fact(FactType.LOCATION, "location.work", place="work"),
        _fact(FactType.ACTIVITY, "activity.working"),
        _fact(FactType.CALENDAR, "calendar.standup", start_time=MORNING.isoformat()),
    ]
    posterior = await _infer(facts, now=MORNING)

    assert posterior.evidence == {
        "part_of_day": "day",
        "day_type": "weekday",
        "calendar": "meeting",
        "location": "work",
        "activity": "focused",
    }
    assert structure.parent_state_of(structure.LATENT, posterior.evidence) == "work|day|meeting"
    ranked = _ranked(posterior)
    assert ranked[0][0] is ContextState.WORKING
    assert ranked[0][1] == pytest.approx(0.90)
    assert ranked[1][0] is ContextState.RESTING
    assert ranked[1][1] == pytest.approx(0.04)
    assert posterior.distribution[ContextState.SOCIALISING] == pytest.approx(0.04)
    assert posterior.state is ContextState.WORKING
    assert posterior.confidence == pytest.approx(0.90)
    assert posterior.confidence > 0.5
