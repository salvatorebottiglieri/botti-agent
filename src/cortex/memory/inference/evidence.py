"""Facts and the clock, mapped to the observed node states of the network.

This is the only place where Memory's symbolic world becomes discrete evidence
(#208). The mapping is **pure**: `now` is a parameter — this module never reads
the clock — and the answer does not depend on the order of `facts` (invariant 7
in `docs/specs/bayesian-context.md`).

A node with no fact behind it is **absent** from `EvidenceBundle.values`, never
set to an invented `unknown` state: variable elimination marginalises an absent
node, while a third value would claim an observation of absence. The one place
where "nothing matched" is itself a fact is the catch-all of a keyword table, and
that is only reached when a fact *does* exist.

`part_of_day`, `day_type` and `calendar` are always observed, so they have no
catch-all: the clock and the absence of a calendar event are still observations.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from cortex.memory.models import Fact, FactType

from .constants import MEETING_WINDOW
from .models import EvidenceBundle

# The place of a location fact, by keyword. Values are node states, tuples are
# the spellings that produce them; the match is exact and case-insensitive, so
# `location.Office` and `payload["place"] == "office"` agree.
PLACE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "home": ("home",),
    "work": ("work", "office"),
}

# `outside` is the catch-all for location, and deliberately not a row above.
# It is a real observation, not a dropped fact: a coordinate pair, a shop or a
# gym tells us the user is not at home and not at work, which is exactly what
# the node's third value means. Without the catch-all an observed place would
# have to become `unknown` — an observation of absence — or be thrown away.
OUTSIDE = "outside"

# The activity name (`activity.<name>`), by keyword. Exact and case-insensitive:
# `reading_docs` is focused while `reading` is leisure, and a substring match
# would conflate the two.
ACTIVITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "focused": ("working", "study", "studying", "coding", "writing", "meeting", "reading_docs"),
    "leisure": ("watching", "tv", "gaming", "reading", "browsing", "music", "social"),
    "active": ("exercise", "running", "walking", "cycling", "driving", "commuting", "gym"),
}

# `idle` is the catch-all for activity, and not a row above. Two different claims
# must not be conflated: **no activity fact at all** leaves the node unobserved
# (and is marginalised), while a fact whose activity name matches no keyword says
# the user is doing something we cannot name — `idle`, an observation.
IDLE = "idle"

# Night is [22:00, 07:00) on the clock carried by `now`.
NIGHT_START_HOUR = 22
NIGHT_END_HOUR = 7

# Saturday and Sunday are `datetime.weekday()` 5 and 6.
WEEKDAY_LAST = 5


def build_evidence(facts: Sequence[Fact], *, now: datetime) -> EvidenceBundle:
    """The observed node states, from the facts and the instant `now`.

    Nodes with no fact behind them are absent from the bundle: absence is
    marginalisation, not a third value.
    """
    values: dict[str, str] = {
        "part_of_day": _part_of_day(now),
        "day_type": _day_type(now),
        "calendar": _calendar(facts, now),
    }

    # `location`/`activity`: the latest fact *is* the current observation — the
    # caller selects active facts, so recency alone decides. `calendar` scans
    # every fact instead, so it filters `is_active()` itself: a retracted event
    # must not be resurrected as a meeting.
    location = _latest(facts, FactType.LOCATION)
    if location is not None:
        values["location"] = _location(location)

    activity = _latest(facts, FactType.ACTIVITY)
    if activity is not None:
        values["activity"] = _activity(activity)

    return EvidenceBundle(values=values)


def _part_of_day(now: datetime) -> str:
    """`night` between 22:00 and 07:00 on the local clock of `now`, else `day`."""
    hour = now.hour
    return "night" if hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR else "day"


def _day_type(now: datetime) -> str:
    """`weekday` from Monday to Friday, `weekend` on Saturday and Sunday."""
    return "weekday" if now.weekday() < WEEKDAY_LAST else "weekend"


def _latest(facts: Sequence[Fact], fact_type: FactType) -> Fact | None:
    """The most recent fact of `fact_type`, or None when there is none.

    Ties on `created_at` are broken by `str(id)` (the greater id wins), which is
    deterministic and independent of the order of `facts`: two facts written in
    the same instant cannot flip the answer when the sequence is reversed.
    """
    candidates = [fact for fact in facts if fact.type == fact_type]
    if not candidates:
        return None
    return max(candidates, key=lambda fact: (fact.created_at, str(fact.id)))


def _location(fact: Fact) -> str:
    """The place of a location fact: `payload["place"]`, else the symbolic repr."""
    place = fact.payload.get("place")
    if isinstance(place, str):
        label = place
    else:
        label = fact.symbolic_repr.removeprefix("location.")
    return _match(label.strip().lower(), PLACE_KEYWORDS, OUTSIDE)


def _activity(fact: Fact) -> str:
    """The activity name of an activity fact, from `activity.<name>`."""
    name = fact.symbolic_repr.removeprefix("activity.").strip().lower()
    return _match(name, ACTIVITY_KEYWORDS, IDLE)


def _match(label: str, table: dict[str, tuple[str, ...]], catch_all: str) -> str:
    """The node value whose keywords contain `label`, else `catch_all`.

    Exact, case-insensitive equality: the caller lowercases, and the table's own
    declaration order is the precedence when one label could match two values.
    """
    for value, keywords in table.items():
        if label in keywords:
            return value
    return catch_all


def _calendar(facts: Sequence[Fact], now: datetime) -> str:
    """`meeting` when an active calendar fact started within the window, else `free`.

    The window is one-sided and inclusive at both edges — `now - MEETING_WINDOW <=
    start <= now` — because a meeting that has not started is not in progress, and
    the edges are tested. `free` is the answer for an absent, null, non-string or
    unparseable `start_time`, so a malformed fact never fails the reasoning step.
    """
    reference = _as_utc(now)
    for fact in facts:
        if fact.type != FactType.CALENDAR or not fact.is_active():
            continue
        start = _parse_start(fact.payload.get("start_time"))
        if start is not None and reference - MEETING_WINDOW <= start <= reference:
            return "meeting"
    return "free"


def _parse_start(value: object) -> datetime | None:
    """An ISO-8601 `start_time` as an aware instant, or None when it is not one."""
    if not isinstance(value, str):
        return None
    try:
        return _as_utc(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return None


def _as_utc(value: datetime) -> datetime:
    """`value` as UTC; a naive timestamp is read as UTC, not as the machine's zone."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
