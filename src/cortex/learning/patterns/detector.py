"""PatternDetector: evaluate the catalogue over a window of facts, announce what is new.

One loop for every rule. The loop knows about windows, provenance and events; it
knows nothing about *which* pattern it is evaluating — that is the catalogue's
`.dl` file. A rule that needs a new fact type is the only change that reaches
code, and it reaches `projection.py`, not this loop.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from cortex.events.emitter import EventEmitter
from cortex.events.types import EventTypes
from cortex.learning.patterns.catalogue import PatternRule, RuleCatalogueError
from cortex.learning.patterns.projection import project_facts
from cortex.memory.models import Fact
from cortex.validation.logic_engine import LogicEngine

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    """Detection timestamp; a seam so tests can pin the clock."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class PatternMatch:
    """A pattern the catalogue derived from stored facts.

    ``facts`` are the supporting facts in the order the rule's head cites them,
    and ``confidence`` is the weakest of them: a conjunctive derivation is as
    strong as its weakest link.
    """

    rule: str
    description: str
    values: dict[str, str]
    facts: tuple[Fact, ...]
    confidence: float
    window_days: int
    derivation: str
    detected_at: datetime

    @property
    def fact_ids(self) -> tuple[UUID, ...]:
        """The ids of the supporting facts, in derivation order."""
        return tuple(fact.id for fact in self.facts)

    def signature(self) -> str:
        """What makes this pattern "the same pattern" across scans.

        The facts are not in it: the next payment of a known subscription is not
        a new pattern, so the signature is the rule and the values it bound.
        """
        return json.dumps({"rule": self.rule, "values": self.values}, sort_keys=True)

    def to_payload(self) -> dict[str, Any]:
        """The explainable `pattern.detected` payload: rule, values, facts, derivation."""
        return {
            "rule": self.rule,
            "description": self.description,
            "values": dict(self.values),
            "confidence": self.confidence,
            "window_days": self.window_days,
            "fact_ids": [str(fact.id) for fact in self.facts],
            "facts": [
                {
                    "id": str(fact.id),
                    "type": fact.type.value,
                    "natural_lang_repr": fact.natural_lang_repr,
                    "confidence": fact.confidence,
                }
                for fact in self.facts
            ],
            "derivation": self.derivation,
            "detected_at": self.detected_at.isoformat(),
        }


class PatternDetector:
    """Evaluates a rule catalogue over facts and emits `pattern.detected`.

    ``scan`` is pure and synchronous (the engine is); ``scan_and_emit`` publishes
    the patterns that were not already announced, so an hourly scan of an
    unchanged fact base is silent.
    """

    def __init__(
        self,
        rules: Sequence[PatternRule],
        engine: LogicEngine,
        *,
        emitter: EventEmitter | None = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._rules = tuple(rules)
        self._engine = engine
        self._emitter = emitter
        self._clock = clock
        self._announced: set[str] = set()
        for rule in self._rules:
            self._validate_rule(rule)

    def _validate_rule(self, rule: PatternRule) -> None:
        """Refuse a rule whose head cannot cite a fact, before it ever runs."""
        try:
            arity = self._engine.rule_head_arity(rule.clause)
        except ValueError as exc:
            raise RuleCatalogueError(f"{rule.name}: {exc}") from exc
        if arity <= len(rule.output):
            raise RuleCatalogueError(
                f"{rule.name}: the head has {arity} arguments for {len(rule.output)} "
                "output names, leaving no supporting fact ids"
            )

    def scan(self, facts: Sequence[Fact]) -> list[PatternMatch]:
        """Evaluate every rule over the facts inside its own window.

        A rule never sees a fact older than its ``window_days``: the window is
        applied here, per rule, before projection, so no rule text can widen it.
        """
        now = self._clock()
        active = [fact for fact in facts if fact.is_active()]
        matches: list[PatternMatch] = []
        for rule in self._rules:
            cutoff = now - timedelta(days=rule.window_days)
            window = [fact for fact in active if fact.created_at >= cutoff]
            by_id = {str(fact.id): fact for fact in window}
            for answer in self._engine.evaluate_rule(project_facts(window), rule.clause):
                match = self._match(rule, answer, by_id, now)
                if match is not None:
                    matches.append(match)
        return matches

    def _match(
        self,
        rule: PatternRule,
        answer: tuple[str, ...],
        by_id: dict[str, Fact],
        now: datetime,
    ) -> PatternMatch | None:
        """Turn one ground answer into a match, or None when it cannot cite facts."""
        values = dict(zip(rule.output, answer[: len(rule.output)]))
        fact_ids = answer[len(rule.output) :]
        cited = tuple(by_id[fact_id] for fact_id in fact_ids if fact_id in by_id)
        if len(cited) != len(fact_ids) or len(set(fact_ids)) != len(fact_ids):
            # A derivation that repeats a fact, or names one that is not in the
            # window, is not explainable: it cites evidence it cannot show.
            logger.debug("Discarding unprovable %s derivation: %s", rule.name, answer)
            return None
        return PatternMatch(
            rule=rule.name,
            description=rule.description,
            values=values,
            facts=cited,
            confidence=min(fact.confidence for fact in cited),
            window_days=rule.window_days,
            derivation=rule.clause,
            detected_at=now,
        )

    async def scan_and_emit(self, facts: Sequence[Fact]) -> list[PatternMatch]:
        """Scan, then publish the matches not already announced.

        A pattern is news when it appears: the announced set is replaced by what
        this scan found, so an hourly scan of an unchanged fact base is silent
        and a pattern that disappears and comes back is announced again. Returns
        the matches that were published, so a caller can log or test what the
        scan produced without listening on the bus.
        """
        previous = self._announced
        alive: set[str] = set()
        fresh: list[PatternMatch] = []
        for match in self.scan(facts):
            signature = match.signature()
            if signature in alive:
                continue
            alive.add(signature)
            if signature not in previous:
                fresh.append(match)
        self._announced = alive

        for match in fresh:
            if self._emitter is not None:
                await self._emitter.emit(
                    EventTypes.PATTERN_DETECTED,
                    match.to_payload(),
                    salience=match.confidence,
                )
        return fresh
