"""The one orchestration: three reads, one posterior, one count per observation (#209).

The service is the only place that reads the evidence facts, resolves the cells,
asks the kernel and takes the online step. The store is faked by hand — the repo
convention of `tests/memory/test_context_provider.py` — because what is under test
is *which* cells are counted, not the Postgres statement (`test_store.py` owns
that). The fake accumulates every `observe`, exactly as the real UPSERT does.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from cortex.events.types import EventTypes
from cortex.memory.inference import structure
from cortex.memory.inference.constants import CONTEXT_SALIENCE
from cortex.memory.inference.models import ContextPosterior, ContextState, CPTRow
from cortex.memory.inference.network import CellKey
from cortex.memory.inference.service import ContextInferenceService
from cortex.memory.models import Fact, FactMutability, FactType

# A Wednesday, 10:00 UTC: day, weekday, no calendar fact.
NOW = datetime(2024, 5, 15, 10, 0, tzinfo=UTC)

LOCATION_KEY: CellKey = ("location", "day|weekday")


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


class FakeFactStore:
    """Records every write and models the real upsert on `symbolic_repr`.

    The fake keys on the symbolic representation because the invariant under test
    is "one posterior row, never a growing history" (invariant 4); a fake that
    appended would pass whether or not the store upserts.
    """

    def __init__(self) -> None:
        self.calls: list[Fact] = []
        self.rows: dict[str, Fact] = {}

    async def store_inferred(self, fact: Fact) -> Fact:
        self.calls.append(fact)
        self.rows[fact.symbolic_repr] = fact
        return fact


class FakeEventEmitter:
    """Records `(event_type, payload, salience)` for every emit."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object], float]] = []

    async def emit(
        self,
        event_type: str,
        payload: dict[str, object] | None = None,
        *,
        session_id: object = None,
        trace_id: str | None = None,
        salience: float = 0.5,
    ) -> None:
        self.events.append((event_type, dict(payload or {}), salience))


def _fact(fact_type: FactType, symbolic_repr: str, **payload: object) -> Fact:
    return Fact(
        id=uuid.uuid4(),
        type=fact_type,
        symbolic_repr=symbolic_repr,
        payload=dict(payload),
        created_at=NOW,
    )


def _location(place: str) -> Fact:
    return _fact(FactType.LOCATION, "location.ignored", place=place)


def _activity(name: str) -> Fact:
    return _fact(FactType.ACTIVITY, f"activity.{name}")


def _calendar(start: datetime, *, created_at: datetime) -> Fact:
    return Fact(
        id=uuid.uuid4(),
        type=FactType.CALENDAR,
        symbolic_repr=f"calendar.{start.isoformat()}",
        payload={"start_time": start.isoformat()},
        created_at=created_at,
    )


def _service(
    facts: list[Fact] | None = None, rows: dict[CellKey, CPTRow] | None = None
) -> tuple[ContextInferenceService, FakeFactRepository, FakeCPTStore]:
    repository = FakeFactRepository(facts)
    store = FakeCPTStore(rows)
    return ContextInferenceService(repository, store), repository, store


def _wired(
    facts: list[Fact] | None = None, rows: dict[CellKey, CPTRow] | None = None
) -> tuple[ContextInferenceService, FakeFactStore, FakeEventEmitter]:
    """The service with its two optional sinks injected."""
    fact_store = FakeFactStore()
    emitter = FakeEventEmitter()
    service = ContextInferenceService(
        FakeFactRepository(facts),
        FakeCPTStore(rows),
        fact_store=fact_store,
        emitter=emitter,
    )
    return service, fact_store, emitter


def _row(counts: dict[str, int]) -> CPTRow:
    return CPTRow(counts=counts)


# --- the reads: nothing but the three evidence types ---------------------------


async def test_infer_reads_the_three_evidence_types_in_order_and_nothing_else() -> None:
    """LOCATION, ACTIVITY then CALENDAR; the calendar read is the wider one."""
    service, repository, _ = _service()
    await service.infer(now=NOW)
    assert repository.calls == [
        (FactType.LOCATION, 1),
        (FactType.ACTIVITY, 1),
        (FactType.CALENDAR, 10),
    ]


async def test_a_future_calendar_fact_does_not_hide_an_in_progress_meeting() -> None:
    """The calendar read is wider than one row: the newest fact may be a future event.

    `build_evidence` treats any active calendar fact that started inside the
    window as a meeting in progress, so reading one row would let a future event
    hide the meeting the user is actually in.
    """
    in_progress = _calendar(NOW - timedelta(minutes=10), created_at=NOW - timedelta(hours=1))
    future = _calendar(NOW + timedelta(hours=1), created_at=NOW)
    service, _, _ = _service([future, in_progress, _location("work")])

    posterior = await service.infer(now=NOW)

    assert posterior.evidence["calendar"] == "meeting"
    assert posterior.state is ContextState.WORKING


# --- the online update: only fully observed learnable cells --------------------


async def test_a_full_bundle_counts_every_fully_observed_learnable_cell() -> None:
    """One `observe` per learnable node whose parents are all in the bundle.

    The order is the structure's declared node order (`location`, then `activity`),
    not the frozenset's iteration order, which differs between processes.
    """
    service, _, store = _service([_location("home"), _activity("coding")])
    posterior = await service.infer(now=NOW)

    assert posterior.evidence["location"] == "home"
    assert posterior.evidence["activity"] == "focused"
    assert store.observed == [
        ("location", "day|weekday", "home"),
        ("activity", "home|day", "focused"),
    ]


async def test_activity_is_not_counted_when_its_location_parent_is_unobserved() -> None:
    """A half-observed cell cannot be keyed, so it is not learned."""
    service, _, store = _service([_activity("coding")])
    posterior = await service.infer(now=NOW)

    assert "location" not in posterior.evidence
    assert posterior.evidence["activity"] == "focused"
    assert store.observed == []
    assert "activity" not in {node for node, _, _ in store.observed}


async def test_only_learnable_nodes_are_ever_observed() -> None:
    """The union of counted nodes is exactly `LEARNABLE_NODES`; the latent is never asked.

    Invariant 3: `user_state` has no label, so counting it would feed the model its
    own posterior. The store refuses it too (`test_store.py`); the service must not
    even ask.
    """
    service, _, store = _service([_location("home"), _activity("coding")])
    posterior = await service.infer(now=NOW)

    counted = {node for node, _, _ in store.observed}
    assert counted == set(structure.LEARNABLE_NODES)
    assert structure.LATENT not in counted
    for node, parent_state, child in store.observed:
        assert node in structure.LEARNABLE_NODES
        assert node in structure.NODES
        assert parent_state == structure.parent_state_of(node, posterior.evidence)
        assert child in structure.NODES[node].values
        assert child == posterior.evidence[node]


# --- sparse data: below the threshold the row is invisible ---------------------


async def test_nineteen_counts_are_indistinguishable_from_no_row_at_all() -> None:
    """A cell one observation short of the threshold cannot move the posterior."""
    sparse, _, _ = _service(rows={LOCATION_KEY: _row({"outside": 19})})
    absent, _, _ = _service()
    assert (await sparse.infer(now=NOW)).distribution == pytest.approx(
        (await absent.infer(now=NOW)).distribution, abs=1e-15
    )


async def test_twenty_counts_move_the_posterior() -> None:
    """At the threshold the same row becomes visible and the answer changes."""
    learned, _, _ = _service(rows={LOCATION_KEY: _row({"outside": 20})})
    absent, _, _ = _service()
    before = (await learned.infer(now=NOW)).distribution
    after = (await absent.infer(now=NOW)).distribution
    assert any(abs(before[state] - after[state]) > 1e-15 for state in ContextState)


# --- no evidence at all --------------------------------------------------------


async def test_no_facts_still_answers_from_the_clock_and_the_prior() -> None:
    """An empty repository is not an empty bundle: the clock is always observed.

    `structure.LATENT_PRIOR` is the answer to a query with *nothing* observed, and
    `test_network.py` pins that at the kernel. The service never asks it: the clock
    and the absence of a calendar event are observations (invariant 7), so the
    no-fact posterior is that prior conditioned on Wednesday-daytime — never a
    uniform guess, and never `None`.
    """
    service, _, store = _service()
    posterior = await service.infer(now=NOW)

    assert posterior.evidence == {
        "part_of_day": "day",
        "day_type": "weekday",
        "calendar": "free",
    }
    assert posterior.state is ContextState.WORKING
    # No fact observed a place or an activity, so nothing was counted — and the
    # `home|day|free` cell cannot wake up a sleeping state that is 0.00 there.
    assert posterior.samples == {}
    assert posterior.distribution[ContextState.SLEEPING] == 0.0
    assert sum(posterior.distribution.values()) == pytest.approx(1.0, abs=1e-12)
    assert [posterior.distribution[state] for state in ContextState] != pytest.approx(
        structure.LATENT_PRIOR, abs=1e-9
    )
    assert store.observed == []


# --- determinism ---------------------------------------------------------------


async def test_two_inferences_with_the_same_facts_agree_on_the_posterior() -> None:
    """Same facts and instant -> the same posterior; only the counts move.

    The fake accumulates like the real UPSERT, which is the honest fake: a fake
    that forgot the increment would pin a bug in which `samples` never move. The
    counts are read *before* the update, so the second call reports what the first
    one wrote — below the threshold the distribution itself is unchanged.
    """
    service, _, _ = _service([_location("home"), _activity("coding")])
    first = await service.infer(now=NOW)
    second = await service.infer(now=NOW)

    assert first.state is second.state
    assert first.distribution == second.distribution
    assert first.evidence == second.evidence
    assert first.samples == {"location": 0, "activity": 0}
    assert second.samples == {"location": 1, "activity": 1}


# --- the argmax tie-break ------------------------------------------------------


async def test_a_tie_goes_to_the_first_state_in_the_declared_order() -> None:
    """Two states at exactly 0.5 resolve to the earlier one in `ContextState`.

    A fake cell — `user_state` never has a stored row in production — makes the
    tie exact, so the answer is the declared order and not a float accident.
    """
    key: CellKey = ("user_state", "home|day|free")
    tied = _row({"resting": 10, "sleeping": 10})
    service, _, _ = _service([_location("home")], rows={key: tied})
    posterior: ContextPosterior = await service.infer(now=NOW)

    assert list(ContextState)[0] is ContextState.WORKING
    assert posterior.distribution[ContextState.RESTING] == 0.5
    assert posterior.distribution[ContextState.SLEEPING] == 0.5
    assert posterior.state is ContextState.RESTING


# --- the Fact: one per posterior, its confidence is the model's number ---------


async def test_inference_writes_one_context_fact_whose_confidence_is_the_maximum() -> None:
    """Invariant 4: the posterior is one `CONTEXT` fact, confidence = max(distribution).

    Not the evidence engine's logistic answer: ADR-0026 § Decision 5 gives this
    fact's confidence to the model.
    """
    service, fact_store, _ = _wired([_location("home"), _activity("coding")])
    posterior = await service.infer(now=NOW)

    assert len(fact_store.calls) == 1
    (fact,) = fact_store.calls
    assert fact.type is FactType.CONTEXT
    assert fact.mutability is FactMutability.EPHEMERAL
    assert fact.symbolic_repr == "context.inferred"
    assert fact.layer == 1
    assert fact.confidence == max(posterior.distribution.values())
    assert fact.confidence == posterior.confidence
    assert fact.payload == posterior.to_payload()
    assert posterior.state.value in fact.natural_lang_repr
    assert f"P={posterior.confidence:.2f}" in fact.natural_lang_repr


async def test_two_inferences_leave_one_fact_whose_confidence_is_the_latest_maximum() -> None:
    """Invariant 4: the second step updates the row, it does not add one."""
    service, fact_store, _ = _wired([_location("home")])
    await service.infer(now=NOW)
    second = await service.infer(now=NOW)

    assert len(fact_store.rows) == 1
    (stored,) = fact_store.rows.values()
    assert stored.confidence == max(second.distribution.values())
    assert stored is fact_store.calls[-1]


async def test_a_failing_fact_store_propagates_instead_of_being_swallowed() -> None:
    """The caller degrades the dimension; the service never hides the failure."""

    class ExplodingFactStore(FakeFactStore):
        async def store_inferred(self, fact: Fact) -> Fact:
            raise RuntimeError("facts down")

    service = ContextInferenceService(
        FakeFactRepository([_location("home")]),
        FakeCPTStore(),
        fact_store=ExplodingFactStore(),
    )

    with pytest.raises(RuntimeError, match="facts down"):
        await service.infer(now=NOW)


# --- the event: `context.inferred`, salience 0.3 -------------------------------


async def test_inference_emits_context_inferred_with_the_payload_and_salience() -> None:
    """The announcement carries the same contract the Fact does."""
    service, _, emitter = _wired([_location("home")])
    posterior = await service.infer(now=NOW)

    assert len(emitter.events) == 1
    event_type, payload, salience = emitter.events[0]
    assert event_type == EventTypes.CONTEXT_INFERRED == "context.inferred"
    assert payload == posterior.to_payload()
    assert salience == CONTEXT_SALIENCE == 0.3


# --- the unwired service is still the same service -----------------------------


async def test_no_injected_sinks_means_no_write_and_no_event() -> None:
    """An install without the FactStore or an emitter still answers."""
    service = ContextInferenceService(FakeFactRepository([_location("home")]), FakeCPTStore())
    wired, fact_store, emitter = _wired([_location("home")])

    posterior = await service.infer(now=NOW)

    assert service._fact_store is None
    assert service._emitter is None
    assert posterior.distribution == (await wired.infer(now=NOW)).distribution
    assert fact_store.calls and emitter.events
