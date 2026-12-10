"""Facts and the clock become observed node states — and absence stays absence.

The law under test is invariant 7: the bundle is a pure function of the active
facts and the instant, and a node nobody observed is **absent** from
`EvidenceBundle.values` rather than mapped to a third value. Variable
elimination marginalises an absent node; an `unknown` value would claim an
observation of absence (`docs/specs/bayesian-context.md` § System Architecture).

Both keyword tables are parametrised over directly, so an entry added later is
covered without editing this file, and the test id names the keyword it
exercises.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from cortex.memory.inference import evidence, structure
from cortex.memory.inference.constants import MEETING_WINDOW
from cortex.memory.inference.models import EvidenceBundle
from cortex.memory.models import Fact, FactType

# A Wednesday, 10:00 UTC — the reference instant for every clock test.
NOW = datetime(2024, 5, 15, 10, 0, tzinfo=UTC)
ONE_SECOND = timedelta(seconds=1)


def _fact(
    fact_type: FactType,
    symbolic_repr: str = "",
    *,
    payload: dict[str, object] | None = None,
    created_at: datetime = NOW,
    fact_id: uuid.UUID | None = None,
    retracted_at: datetime | None = None,
) -> Fact:
    return Fact(
        id=fact_id or uuid.uuid4(),
        type=fact_type,
        symbolic_repr=symbolic_repr,
        payload=dict(payload or {}),
        created_at=created_at,
        retracted_at=retracted_at,
    )


def _bundle(*facts: Fact, now: datetime = NOW) -> EvidenceBundle:
    return evidence.build_evidence(list(facts), now=now)


def _place(place: object, *, now: datetime = NOW) -> str:
    """The location node observed from one payload `place`."""
    fact = _fact(FactType.LOCATION, "location.ignored", payload={"place": place})
    return _bundle(fact, now=now).values["location"]


def _calendar(start_time: object, **kwargs: object) -> Fact:
    return _fact(
        FactType.CALENDAR,
        "calendar.standup",
        payload={"start_time": start_time},
        **kwargs,
    )


PLACE_CASES = [
    pytest.param(value, keyword, id=f"{value}<-{keyword}")
    for value, keywords in evidence.PLACE_KEYWORDS.items()
    for keyword in keywords
]

ACTIVITY_CASES = [
    pytest.param(value, keyword, id=f"{value}<-{keyword}")
    for value, keywords in evidence.ACTIVITY_KEYWORDS.items()
    for keyword in keywords
]


# --- location: every keyword of the table, read from the table -----------------


@pytest.mark.parametrize(("expected", "keyword"), PLACE_CASES)
def test_every_place_keyword_maps_to_its_node_value(expected: str, keyword: str) -> None:
    """Each keyword of `PLACE_KEYWORDS` names the observation it produces."""
    assert expected in structure.NODES["location"].values
    assert _place(keyword) == expected
    # The mapping is case-insensitive: a place is a place however it was written.
    assert _place(keyword.upper()) == expected


@pytest.mark.parametrize("place", ["gym", "41.9028,12.4964", "supermarket", ""])
def test_an_unrecognised_place_is_observed_as_outside(place: str) -> None:
    """The catch-all is a real observation, not a dropped fact."""
    assert _place(place) == "outside"
    # `outside` is the catch-all; it has no keywords of its own.
    assert "outside" not in evidence.PLACE_KEYWORDS


def test_the_place_falls_back_to_the_symbolic_repr_without_a_payload_value() -> None:
    """`payload["place"]` first, else `symbolic_repr` with `location.` stripped."""
    assert _bundle(_fact(FactType.LOCATION, "location.Home")).values["location"] == "home"
    assert _bundle(_fact(FactType.LOCATION, "location.OFFICE")).values["location"] == "work"
    # A payload place that is not a string does not win over the symbolic repr.
    typed = _fact(FactType.LOCATION, "location.work", payload={"place": None})
    assert _bundle(typed).values["location"] == "work"


# --- activity: every keyword of the table, read from the table -----------------


@pytest.mark.parametrize(("expected", "keyword"), ACTIVITY_CASES)
def test_every_activity_keyword_maps_to_its_node_value(expected: str, keyword: str) -> None:
    """Each keyword of `ACTIVITY_KEYWORDS` names the observation it produces."""
    assert expected in structure.NODES["activity"].values
    fact = _fact(FactType.ACTIVITY, f"activity.{keyword}")
    assert _bundle(fact).values["activity"] == expected
    upper = _fact(FactType.ACTIVITY, f"activity.{keyword.upper()}")
    assert _bundle(upper).values["activity"] == expected


@pytest.mark.parametrize("name", ["meditating", "yoga_nidra", ""])
def test_an_unrecognised_activity_is_idle(name: str) -> None:
    """A fact with an unnameable activity is `idle` — the catch-all, not absence."""
    fact = _fact(FactType.ACTIVITY, f"activity.{name}" if name else "activity")
    assert _bundle(fact).values["activity"] == "idle"
    assert "idle" not in evidence.ACTIVITY_KEYWORDS


# --- absence is marginalisation, not a third value -----------------------------


def test_no_facts_leaves_location_and_activity_unobserved() -> None:
    """The clock and the calendar are always observed; a missing fact is absent."""
    bundle = _bundle()
    assert "location" not in bundle.values
    assert "activity" not in bundle.values
    assert bundle.values == {
        "part_of_day": "day",
        "day_type": "weekday",
        "calendar": "free",
    }
    # No node is ever observed as an invented `unknown` state.
    assert "unknown" not in bundle.values.values()


def test_a_fact_of_another_type_observes_nothing() -> None:
    """Only LOCATION, ACTIVITY and CALENDAR facts are evidence for these nodes."""
    facts = [_fact(FactType.TIME, "time.morning"), _fact(FactType.WEATHER, "weather.sunny")]
    bundle = _bundle(*facts)
    assert "location" not in bundle.values
    assert "activity" not in bundle.values


# --- the clock -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        pytest.param(datetime(2024, 5, 15, 21, 59, tzinfo=UTC), "day", id="21:59"),
        pytest.param(datetime(2024, 5, 15, 22, 0, tzinfo=UTC), "night", id="22:00"),
        pytest.param(datetime(2024, 5, 15, 23, 59, tzinfo=UTC), "night", id="23:59"),
        pytest.param(datetime(2024, 5, 15, 0, 0, tzinfo=UTC), "night", id="00:00"),
        pytest.param(datetime(2024, 5, 15, 6, 59, tzinfo=UTC), "night", id="06:59"),
        pytest.param(datetime(2024, 5, 15, 7, 0, tzinfo=UTC), "day", id="07:00"),
    ],
)
def test_part_of_day_comes_from_the_local_hour(now: datetime, expected: str) -> None:
    """Night is `[22:00, 07:00)` on the clock carried by `now`; both edges included."""
    assert expected in structure.NODES["part_of_day"].values
    assert _bundle(now=now).values["part_of_day"] == expected


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        pytest.param(datetime(2024, 5, 15, 12, 0, tzinfo=UTC), "weekday", id="wednesday"),
        pytest.param(datetime(2024, 5, 17, 12, 0, tzinfo=UTC), "weekday", id="friday"),
        pytest.param(datetime(2024, 5, 18, 12, 0, tzinfo=UTC), "weekend", id="saturday"),
        pytest.param(datetime(2024, 5, 19, 12, 0, tzinfo=UTC), "weekend", id="sunday"),
    ],
)
def test_day_type_comes_from_the_weekday(now: datetime, expected: str) -> None:
    """Saturday and Sunday are the weekend; Monday to Friday are not."""
    assert expected in structure.NODES["day_type"].values
    assert _bundle(now=now).values["day_type"] == expected


# --- calendar: the meeting window, one-sided and inclusive at both edges -------


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        pytest.param(-MEETING_WINDOW - ONE_SECOND, "free", id="one-second-before"),
        pytest.param(-MEETING_WINDOW, "meeting", id="window-start-inclusive"),
        pytest.param(-MEETING_WINDOW + ONE_SECOND, "meeting", id="just-inside-the-start"),
        pytest.param(timedelta(0), "meeting", id="now"),
        pytest.param(ONE_SECOND, "free", id="one-second-after"),
    ],
)
def test_the_calendar_window_edges_are_inclusive(offset: timedelta, expected: str) -> None:
    """`[now - MEETING_WINDOW, now]` is a meeting; one second outside either edge is not."""
    start = (NOW + offset).isoformat()
    assert expected in structure.NODES["calendar"].values
    assert _bundle(_calendar(start)).values["calendar"] == expected


def test_a_start_in_the_future_is_not_a_meeting() -> None:
    """The window looks backwards only: a meeting that has not started is not in progress."""
    future = (NOW + timedelta(minutes=55)).isoformat()
    assert _bundle(_calendar(future)).values["calendar"] == "free"
    # The near edge is `now` itself, and it is inclusive.
    assert _bundle(_calendar(NOW.isoformat())).values["calendar"] == "meeting"


def test_any_calendar_fact_in_the_window_is_a_meeting() -> None:
    """One match is enough; a far-away event does not hide it."""
    facts = [
        _calendar((NOW + timedelta(days=2)).isoformat()),
        _calendar(NOW.isoformat()),
    ]
    assert _bundle(*facts).values["calendar"] == "meeting"


@pytest.mark.parametrize(
    "start_time",
    [
        pytest.param("next tuesday", id="unparseable"),
        pytest.param("2024-13-45T99:99:99", id="out-of-range-iso"),
        pytest.param("", id="empty"),
        pytest.param(None, id="null"),
        pytest.param(1700000000, id="not-a-string"),
        pytest.param(["2024-05-15T10:00:00"], id="a-list"),
    ],
)
def test_a_bad_start_time_is_free_and_never_raises(start_time: object) -> None:
    """An unparseable, null or non-string start_time is `free`, never an exception."""
    assert _bundle(_calendar(start_time)).values["calendar"] == "free"


def test_a_missing_start_time_is_free() -> None:
    """No `start_time` key at all is `free`, not a `KeyError`."""
    assert _bundle(_fact(FactType.CALENDAR, "calendar.standup")).values["calendar"] == "free"


def test_a_naive_start_time_is_read_as_utc() -> None:
    """A naive timestamp has no zone to convert, so it is taken to be UTC."""
    naive = (NOW - timedelta(minutes=30)).replace(tzinfo=None)
    assert naive.tzinfo is None
    assert _bundle(_calendar(naive.isoformat())).values["calendar"] == "meeting"
    # Read as UTC, two hours earlier is outside the window; read as local it would not be.
    earlier = (NOW - timedelta(hours=2)).replace(tzinfo=None)
    assert _bundle(_calendar(earlier.isoformat())).values["calendar"] == "free"


def test_an_offset_aware_start_time_is_compared_as_an_instant() -> None:
    """`+02:00` is the same address as `UTC` after the conversion."""
    start = (NOW - timedelta(minutes=15)).astimezone(timezone(timedelta(hours=2)))
    assert _bundle(_calendar(start.isoformat())).values["calendar"] == "meeting"


def test_an_inactive_calendar_fact_is_not_a_meeting() -> None:
    """Only active facts count: a retracted event is not happening."""
    fact = _calendar(NOW.isoformat(), retracted_at=NOW)
    assert _bundle(fact).values["calendar"] == "free"


# --- the latest fact, and the tie-break ----------------------------------------


def test_the_latest_location_fact_wins() -> None:
    """Recency decides, not the order of the sequence."""
    older = _fact(FactType.LOCATION, "location.home", created_at=NOW - timedelta(minutes=5))
    newer = _fact(FactType.LOCATION, "location.office", created_at=NOW)
    assert _bundle(older, newer).values["location"] == "work"
    assert _bundle(newer, older).values["location"] == "work"


def test_the_latest_activity_fact_wins() -> None:
    """Same rule for the activity node."""
    older = _fact(FactType.ACTIVITY, "activity.tv", created_at=NOW - timedelta(minutes=5))
    newer = _fact(FactType.ACTIVITY, "activity.coding", created_at=NOW)
    assert _bundle(older, newer).values["activity"] == "focused"
    assert _bundle(newer, older).values["activity"] == "focused"


def test_a_tie_on_created_at_is_broken_by_the_fact_id() -> None:
    """The tie-break is `str(id)`: the greater id wins, whichever order it arrives in."""
    low = _fact(FactType.LOCATION, "location.home", created_at=NOW, fact_id=uuid.UUID(int=1))
    high = _fact(FactType.LOCATION, "location.office", created_at=NOW, fact_id=uuid.UUID(int=2))
    assert str(high.id) > str(low.id)
    assert _bundle(low, high).values["location"] == "work"
    assert _bundle(high, low).values["location"] == "work"


# --- purity (invariant 7) ------------------------------------------------------


def _rich_facts() -> list[Fact]:
    return [
        _fact(FactType.LOCATION, "location.home", created_at=NOW - timedelta(minutes=10)),
        _fact(FactType.LOCATION, "location.office", created_at=NOW),
        _fact(FactType.ACTIVITY, "activity.coding", created_at=NOW),
        _calendar((NOW - timedelta(minutes=20)).isoformat()),
    ]


def test_the_bundle_is_a_pure_function_of_facts_and_now() -> None:
    """Same facts and same instant -> the same bundle."""
    facts = _rich_facts()
    first = evidence.build_evidence(facts, now=NOW)
    second = evidence.build_evidence(facts, now=NOW)
    assert first == second
    assert first is not second
    assert first.values is not second.values


def test_reversing_the_fact_list_changes_nothing() -> None:
    """The answer does not depend on the order of the input sequence."""
    facts = _rich_facts()
    forward = evidence.build_evidence(facts, now=NOW)
    backward = evidence.build_evidence(list(reversed(facts)), now=NOW)
    assert forward == backward
    assert forward.values == backward.values
    # "In the same order": the bundle's key order is fixed, not the input's.
    assert list(forward.values) == list(backward.values)
