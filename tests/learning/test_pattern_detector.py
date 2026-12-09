"""Pattern detection end to end: seeded facts in, `pattern.detected` out.

The detector's contract is the whole slice's acceptance criteria (#122):

- a rule detects a real pattern from facts and cites the facts it used;
- the emitted payload is explainable (derivation, values, fact ids);
- rules are data — a new `.dl` file is a new pattern, no loop change;
- a rule never sees a fact older than its own window.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from cortex.events.bus import EventBus
from cortex.events.emitter import EventEmitter
from cortex.events.types import EventTypes
from cortex.learning.patterns import (
    PatternDetector,
    PatternRule,
    RuleCatalogueError,
    builtin_catalogue,
    load_catalogue,
)
from cortex.memory.models import Fact, FactType
from cortex.validation.logic_engine import LogicEngine

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def payment_fact(
    merchant: str,
    amount: float,
    *,
    days_ago: int = 0,
    confidence: float = 0.9,
) -> Fact:
    """A payment fact as the sensory extractor writes it."""
    return Fact(
        id=uuid4(),
        type=FactType.PAYMENT,
        symbolic_repr=f"payment.{merchant}",
        natural_lang_repr=f"Paid {amount} at {merchant}",
        payload={"amount": amount, "currency": "EUR", "merchant_name": merchant},
        confidence=confidence,
        created_at=NOW - timedelta(days=days_ago),
    )


def location_fact(place: str, *, days_ago: int = 0, confidence: float = 0.9) -> Fact:
    """A location fact as the sensory extractor writes it."""
    return Fact(
        id=uuid4(),
        type=FactType.LOCATION,
        symbolic_repr=f"location.{place}",
        natural_lang_repr=f"At {place}",
        payload={"place": place},
        confidence=confidence,
        created_at=NOW - timedelta(days=days_ago),
    )


def make_detector(
    rules: tuple[PatternRule, ...] | None = None, bus: EventBus | None = None
) -> PatternDetector:
    """A detector over the built-in catalogue, with the clock pinned to ``NOW``."""
    return PatternDetector(
        rules if rules is not None else builtin_catalogue(),
        LogicEngine(),
        emitter=EventEmitter(bus, "learning") if bus is not None else None,
        clock=lambda: NOW,
    )


def subscriptions() -> list[Fact]:
    """Three netflix charges inside the payment window."""
    return [
        payment_fact("netflix", 12.99, days_ago=80),
        payment_fact("netflix", 12.99, days_ago=50),
        payment_fact("netflix", 12.99, days_ago=20),
    ]


def test_a_recurring_payment_is_detected_and_cites_its_facts():
    """Three matching charges are a subscription, and every charge is provenance."""
    facts = subscriptions()

    matches = make_detector().scan(facts)

    assert len(matches) == 1
    match = matches[0]
    assert match.rule == "recurring_payment"
    assert match.values == {"merchant": "netflix", "amount_band": "13.0"}
    assert [fact.id for fact in match.facts] == [fact.id for fact in facts]
    assert match.window_days == 90


def test_a_rule_does_not_see_a_fact_outside_its_window():
    """The same three charges, all older than 90 days, are not a current pattern."""
    facts = [
        payment_fact("netflix", 12.99, days_ago=100),
        payment_fact("netflix", 12.99, days_ago=95),
        payment_fact("netflix", 12.99, days_ago=91),
    ]

    assert make_detector().scan(facts) == []


def test_one_fact_inside_the_window_is_not_enough():
    """Two current charges plus one expired charge are two occurrences, not three."""
    facts = [
        payment_fact("netflix", 12.99, days_ago=91),
        payment_fact("netflix", 12.99, days_ago=30),
        payment_fact("netflix", 12.99, days_ago=10),
    ]

    assert make_detector().scan(facts) == []


def test_different_merchants_or_amounts_do_not_add_up():
    """A subscription is one merchant at one amount band, not three payments."""
    detector = make_detector()
    other_merchant = [
        payment_fact("netflix", 12.99),
        payment_fact("netflix", 12.99),
        payment_fact("spotify", 12.99),
    ]
    other_amount = [
        payment_fact("netflix", 12.99),
        payment_fact("netflix", 12.99),
        payment_fact("netflix", 24.99),
    ]

    assert detector.scan(other_merchant) == []
    assert detector.scan(other_amount) == []


def test_a_placeholder_merchant_or_place_is_not_a_value():
    """`payment.unknown` and `location.current` are the extractor saying "no value"."""
    unknown_payments = [
        Fact(
            type=FactType.PAYMENT,
            symbolic_repr="payment.unknown",
            natural_lang_repr="Paid at unknown",
            payload={"amount": 12.99},
            created_at=NOW,
        )
        for _ in range(3)
    ]
    current_places = [
        Fact(
            type=FactType.LOCATION,
            symbolic_repr="location.current",
            natural_lang_repr="At current location",
            payload={},
            created_at=NOW,
        )
        for _ in range(3)
    ]

    detector = make_detector()

    assert detector.scan(unknown_payments) == []
    assert detector.scan(current_places) == []


def test_a_retracted_fact_is_not_evidence():
    """A retracted charge cannot support a pattern."""
    facts = subscriptions()
    facts[0].retracted_at = NOW - timedelta(days=5)

    assert make_detector().scan(facts) == []


def test_an_answer_that_cannot_cite_its_facts_is_discarded():
    """A head argument outside `output` must be a fact id; a value is not explainable."""
    misdeclared = PatternRule(
        name="pair",
        description="A rule whose output hides the amount slot, so it reads as a fact id.",
        window_days=90,
        output=("merchant",),
        clause="pair(Merchant, Amount, Id) <= payment(Merchant, Amount, 1, Id)",
    )

    assert make_detector((misdeclared,)).scan([payment_fact("netflix", 12.99)]) == []


def test_a_hand_built_rule_is_validated_at_construction():
    """A detector built around a rule it could not explain fails before it scans."""
    bad = PatternRule(
        name="bad",
        description="A rule over a predicate no projector emits.",
        window_days=90,
        output=("merchant",),
        clause="bad(Merchant, Id) <= nope(Merchant, Id)",
    )

    with pytest.raises(RuleCatalogueError, match="no projector emits nope"):
        make_detector((bad,))


def test_a_routine_place_is_detected():
    """The location rule proves the loop is generic: same shape, different data."""
    facts = [
        location_fact("office", days_ago=20),
        location_fact("office", days_ago=10),
        location_fact("office", days_ago=2),
        location_fact("gym", days_ago=1),
    ]

    matches = make_detector().scan(facts)

    assert [(match.rule, match.values) for match in matches] == [
        ("routine_place", {"place": "office"})
    ]


def test_confidence_is_the_weakest_supporting_fact():
    """A chain of evidence is as strong as its weakest link, not its average."""
    facts = subscriptions()
    facts[0].confidence = 0.6
    facts[1].confidence = 0.95
    facts[2].confidence = 0.9

    match = make_detector().scan(facts)[0]

    assert match.confidence == pytest.approx(0.6)


async def test_the_event_payload_is_explainable():
    """`pattern.detected` carries the rule, its values, its facts and the derivation."""
    bus = EventBus()
    await bus.start()
    received: list[dict] = []

    async def collect(event) -> None:
        received.append(event.payload)

    await bus.subscribe(EventTypes.PATTERN_DETECTED, collect)
    facts = subscriptions()

    matches = await make_detector(bus=bus).scan_and_emit(facts)
    await bus.stop()

    assert matches and len(received) == 1
    payload = received[0]
    assert payload["rule"] == "recurring_payment"
    assert payload["values"] == {"merchant": "netflix", "amount_band": "13.0"}
    assert payload["confidence"] == pytest.approx(0.9)
    assert payload["window_days"] == 90
    assert payload["fact_ids"] == [str(fact.id) for fact in facts]
    assert payload["facts"] == [
        {
            "id": str(fact.id),
            "type": "payment",
            "natural_lang_repr": fact.natural_lang_repr,
            "confidence": fact.confidence,
        }
        for fact in facts
    ]
    assert payload["derivation"].startswith("recurring_payment(")
    assert payload["detected_at"] == NOW.isoformat()


async def test_a_pattern_is_announced_once_while_it_stays_detected():
    """The scan runs hourly: the pattern is news when it appears, not every hour."""
    bus = EventBus()
    await bus.start()
    seen: list[str] = []

    async def collect(event) -> None:
        seen.append(event.payload["rule"])

    await bus.subscribe(EventTypes.PATTERN_DETECTED, collect)
    detector = make_detector(bus=bus)

    first = await detector.scan_and_emit(subscriptions())
    second = await detector.scan_and_emit(subscriptions())
    await bus.stop()

    assert [match.rule for match in first] == ["recurring_payment"]
    assert second == []
    assert seen == ["recurring_payment"]


async def test_a_pattern_that_disappears_and_returns_is_news_again():
    """Only a pattern that is still there is "already announced"."""
    bus = EventBus()
    await bus.start()
    seen: list[str] = []

    async def collect(event) -> None:
        seen.append(event.payload["rule"])

    await bus.subscribe(EventTypes.PATTERN_DETECTED, collect)
    detector = make_detector(bus=bus)

    await detector.scan_and_emit(subscriptions())
    await detector.scan_and_emit([])
    returned = await detector.scan_and_emit(subscriptions())
    await bus.stop()

    assert [match.rule for match in returned] == ["recurring_payment"]
    assert seen == ["recurring_payment", "recurring_payment"]


def test_a_new_rule_file_is_a_new_pattern_with_no_loop_change(tmp_path: Path):
    """The whole point: adding a `.dl` over the projected facts adds a pattern."""
    for path in (Path(__file__).parents[2] / "src/cortex/learning/patterns/rules").glob("*.dl"):
        (tmp_path / path.name).write_text(path.read_text())
    (tmp_path / "single_payment.dl").write_text(
        "# name: single_payment\n"
        "# description: One charge of the window.\n"
        "# window_days: 45\n"
        "# output: merchant\n"
        "single_payment(Merchant, Id) <= payment(Merchant, Amount, 1, Id)\n"
    )
    facts = [payment_fact("netflix", 12.99, days_ago=3)]

    matches = make_detector(load_catalogue(tmp_path)).scan(facts)

    assert [match.rule for match in matches] == ["single_payment"]
    assert [fact.id for fact in matches[0].facts] == [fact.id for fact in facts]
