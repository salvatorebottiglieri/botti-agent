---
feature: pattern-detectors
repo: salvatorebottiglieri/botti-agent
branch: feat-122-datalog-detectors
tracker: https://github.com/salvatorebottiglieri/botti-agent/issues/122
---

# Pattern Detectors

> Single source of truth for the symbolic pattern detectors.
> **Update this document whenever a rule format, a projector or a payload field changes.**
> Rationale and rejected alternatives: `docs/adr/0024-datalog-pattern-detectors.md`.
> Vocabulary: `CONTEXT.md` (`## Patterns`). Engine: ADR-0007, `cortex.validation.LogicEngine`.
>
> **Status: implemented (#122).** `src/cortex/learning/patterns/` holds the catalogue loader,
> the projection, the detector loop and the two shipped rules; the composition root starts an
> hourly scan and the detector publishes `pattern.detected`.

Not to be confused with the **learned rules** (`cortex.rules`, ADR-0020,
[`rule-system.md`](rule-system.md)): those are prescriptions scored by the outcomes of their
uses. A **pattern rule** is a declarative query over facts that fires or does not, and every
firing cites the facts that support it.

## Pieces

| Piece | Path | Role |
|---|---|---|
| Catalogue | `src/cortex/learning/patterns/catalogue.py` | `PatternRule`, `load_catalogue(directory)`, `builtin_catalogue()`, `RuleCatalogueError` |
| Rules (data) | `src/cortex/learning/patterns/rules/*.dl` | One rule per file: header + one Datalog clause |
| Projection | `src/cortex/learning/patterns/projection.py` | `Fact` → ground atoms, with occurrence order and value bands |
| Detector | `src/cortex/learning/patterns/detector.py` | `PatternDetector.scan` / `.scan_and_emit`, `PatternMatch` |
| Engine | `src/cortex/validation/logic_engine.py` | `evaluate_rule(facts, rule)`, `ground_atom(...)`, `rule_head_arity(rule)` |

`cortex.learning` publishes `PatternDetector`, `PatternMatch`, `PatternRule` and
`builtin_catalogue` through its package `__init__` (its door, ADR-0023); `load_catalogue` and
`RuleCatalogueError` are reached from `cortex.learning.patterns`, which the composition root and
the tests may import directly.

## Rule file format

```
# name: recurring_payment
# description: The user pays the same merchant a similar amount at least three times in ninety days.
# window_days: 90
# output: merchant, amount
recurring_payment(Merchant, Amount, First, Second, Third) <=
    payment(Merchant, Amount, 1, First) &
    payment(Merchant, Amount, 2, Second) &
    payment(Merchant, Amount, 3, Third)
```

- The header is the leading `#`/blank lines, `# key: value`. **`name`, `description`,
  `window_days`, `output` are all required**, and an unknown key is an error, so a typo fails
  loudly instead of defaulting.
- `name` must equal the file stem; the name is the pattern's identity in the payload.
- `window_days` is an integer ≥ 1. The detector keeps only facts with
  `created_at >= now - window_days` before evaluating the rule. A rule cannot widen its window.
- `output` names the head's **leading** arguments. The remaining head arguments are the
  supporting fact ids. The catalogue refuses a rule whose head has no room for an id.
- The clause is the rest of the file, in the strict Datalog subset the engine accepts: atoms
  with predicates, uppercase variables, quoted/lowercase constants, `<=` (or `:-`) and `&`. No
  comparisons, arithmetic, negation or aggregation — `pyDatalog` compiles what it is given, and
  this subset is what keeps a rule a datum instead of code.
- No rule subsumption, priority or conflict resolution: two rules that both fire both emit. A
  rule that must not fire in some situation says so by not matching.

## Projection

The projection is where the powers the rule language lacks live. One projector per fact type;
a rule over a fact type that has no projector cannot see it.

| Predicate | Atom | Source fact | Notes |
|---|---|---|---|
| `payment` | `payment(merchant, amount_band, occurrence, fact_id)` | `FactType.PAYMENT` (active) | merchant from `payload.merchant_name`/`payload.merchant`, else the `symbolic_repr` suffix; amount band from `payload.amount` at 0.1 precision; occurrence ordered by `created_at` per (merchant, band) |
| `location` | `location(place, occurrence, fact_id)` | `FactType.LOCATION` (active) | place from `payload.place`, else the `symbolic_repr` suffix; occurrence per place |

- A fact that cannot produce its columns (no merchant, no numeric amount, no place) is skipped.
- Values are sanitised by `ground_atom`; the fact id is always the last argument, which is what
  makes the answer self-explaining.
- **Occurrence order is the whole trick.** "At least three times" is written as three conjuncts
  on occurrences `1`, `2`, `3`; there is no counter, so the rule needs no aggregation. A fact id
  repeated inside one answer, or an id that is not in the window, makes the answer
  unexplainable and the detector discards it.

## The detector

`PatternDetector(rules, engine, *, emitter=None, clock=utcnow)` validates every rule's head
layout against `engine.rule_head_arity` at construction, so a bad catalogue fails at wiring
time.

`scan(facts) -> list[PatternMatch]` — pure and synchronous. For each rule it (1) filters to
active facts inside the rule's window, (2) projects them, (3) evaluates the rule, (4) maps each
answer's leading arguments to `values` and the rest to `Fact`s, and (5) sets confidence to the
minimum of the cited facts' confidences. Order is rule order, then the engine's sorted answers.

`async scan_and_emit(facts) -> list[PatternMatch]` — scans, publishes the matches whose
signature `(rule, values)` is not already in the announcement set, and returns the ones it
published. The remembered set is replaced by what each scan found, so a pattern is news when
it appears and news again when it comes back; it is in memory only, so a restart announces the
current patterns once more.

## `pattern.detected` payload

| Field | Type | Meaning |
|---|---|---|
| `rule` | `str` | The rule name (the `.dl` file stem) |
| `description` | `str` | The rule file's description |
| `values` | `dict[str, str]` | The head's leading arguments, named by `output` |
| `confidence` | `float` | Minimum confidence of the cited facts; also the event's `salience` |
| `window_days` | `int` | The rule's window |
| `fact_ids` | `list[str]` | The supporting fact ids, in derivation order |
| `facts` | `list[dict]` | `id`, `type`, `natural_lang_repr`, `confidence` for each cited fact |
| `derivation` | `str` | The clause that fired, normalised to one line |
| `detected_at` | `str` | ISO-8601 UTC timestamp of the scan |

The event is published with `source_module="learning"` and `session_id=None` (a pattern is about
the user, not a conversation).

## Shipped rules

| Rule | Window | Output | Detects |
|---|---|---|---|
| `recurring_payment` | 90 days | merchant, amount | The same merchant at the same amount band at least three times — a subscription |
| `routine_place` | 30 days | place | The same place at least three times — a routine |

## Wiring

`main.initialize_app` builds the detector with `builtin_catalogue()`, one `LogicEngine` and
`EventEmitter(bus, "learning")`, and starts `_pattern_scan_loop`: every
`PATTERN_SCAN_INTERVAL_SECONDS` (3600) it reads `fact_repository.get_recent(limit=
PATTERN_SCAN_FACT_LIMIT)` (500) and calls `scan_and_emit`. A failure is logged and costs one
interval. The task is cancelled in `CortexApp.shutdown`.

## Invariants

| # | Invariant | Broken by |
|---|---|---|
| P1 | No detection on a fact outside the rule's window | filtering after projection, or a per-rule window read from the clause |
| P2 | Every emitted pattern cites at least one fact, and every cited fact exists and is active | removing the head-layout check, or the id round-trip guard |
| P3 | Adding a rule needs no change to the detector loop | a rule-specific branch in `detector.py` |
| P4 | A rule is data, never code | accepting clauses outside the strict grammar, or arithmetic in a clause |
| P5 | Confidence is the minimum of the cited facts' confidences | switching to an average without updating this table |
| P6 | A pattern is announced once while it stays detected, and again when it returns | dropping the signature set, making the signature include fact ids, or never pruning stale signatures |
