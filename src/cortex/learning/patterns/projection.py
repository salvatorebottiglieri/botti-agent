"""Projection of Facts into the ground atoms a catalogue's rules join over.

Datalog has no aggregation, and the catalogue's grammar has no comparisons or
arithmetic (it is the grammar that gates LLM proofs, ADR-0007). So the two things
a rule cannot say live here, once per fact type:

- **order** — "at least three times" becomes ``occurrence 1``, ``2``, ``3``,
  assigned over the facts of a group in ``created_at`` order (ties broken by id,
  so two scans order the same facts the same way);
- **a band** — an amount matches another at 0.1 precision, so ``12.99`` and
  ``13.00`` are the same subscription price.

Every atom carries the fact id last, which is what makes the answer explainable:
the detector maps the id back to the ``Fact`` and never guesses provenance.

The caller passes the facts already filtered to active and inside a rule's
window. A new rule over a projected predicate is a new ``.dl`` file; a new
predicate is a row in ``_PROJECTORS`` (see `docs/specs/datalog-detectors.md`).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

from cortex.memory.models import Fact, FactType
from cortex.validation import ground_atom

#: Quantisation of an amount used as a matching band.
AMOUNT_PRECISION = 1

#: The placeholders the sensory extractor writes when it has no real value.
_MISSING_VALUES = frozenset({"unknown", "current"})

def project_facts(facts: Sequence[Fact]) -> list[str]:
    """Return the ground Datalog atoms for ``facts``, one atom per projectable fact."""
    return [
        atom
        for predicate, fact_type, key_of in _PROJECTORS
        for atom in _grouped_atoms(facts, fact_type, predicate, key_of)
    ]


def _grouped_atoms(
    facts: Sequence[Fact],
    fact_type: FactType,
    predicate: str,
    key_of: Callable[[Fact], tuple[str, ...] | None],
) -> list[str]:
    """One atom per fact, with its occurrence index among the facts it groups with."""
    groups: dict[tuple[str, ...], list[Fact]] = {}
    for fact in facts:
        if fact.type != fact_type:
            continue
        key = key_of(fact)
        if key is not None:
            groups.setdefault(key, []).append(fact)

    atoms: list[str] = []
    for key, group in groups.items():
        ordered = sorted(group, key=lambda fact: (fact.created_at, str(fact.id)))
        for occurrence, fact in enumerate(ordered, start=1):
            atoms.append(ground_atom(predicate, *key, occurrence, fact.id))
    return atoms


def _payment_key(fact: Fact) -> tuple[str, ...] | None:
    """``(merchant, amount_band)``; a payment without either is not projectable."""
    merchant = _known(_payload_text(fact, "merchant_name", "merchant") or _symbolic_suffix(fact))
    band = amount_band(fact.payload.get("amount"))
    if not merchant or band is None:
        return None
    return merchant, band


def _location_key(fact: Fact) -> tuple[str, ...] | None:
    """``(place,)``; a location fact without a place is not projectable."""
    place = _known(_payload_text(fact, "place") or _symbolic_suffix(fact))
    return (place,) if place else None


#: One row per projected predicate: ``(predicate, fact type, key of a fact)``.
#: The key becomes the atom's leading arguments; occurrence and fact id follow.
_PROJECTORS: tuple[
    tuple[str, FactType, Callable[[Fact], tuple[str, ...] | None]], ...
] = (
    ("payment", FactType.PAYMENT, _payment_key),
    ("location", FactType.LOCATION, _location_key),
)

#: The predicates a rule body may name, and the fact types a scan reads.
PROJECTABLE_PREDICATES: frozenset[str] = frozenset(
    predicate for predicate, _, _ in _PROJECTORS
)
PROJECTED_FACT_TYPES: tuple[FactType, ...] = tuple(
    fact_type for _, fact_type, _ in _PROJECTORS
)


def amount_band(amount: object) -> str | None:
    """Quantise an amount to ``AMOUNT_PRECISION`` decimals, or None when it is not one."""
    try:
        value = float(amount)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return f"{round(value, AMOUNT_PRECISION):.{AMOUNT_PRECISION}f}"


def _known(value: str) -> str:
    """Return ``value``, or "" when it is the extractor's placeholder for "no value"."""
    return "" if value.strip().lower() in _MISSING_VALUES else value.strip()


def _payload_text(fact: Fact, *keys: str) -> str:
    for key in keys:
        value = fact.payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _symbolic_suffix(fact: Fact) -> str:
    """The part after the first dot in ``symbolic_repr`` (``payment.netflix``)."""
    return fact.symbolic_repr.partition(".")[2].strip()
