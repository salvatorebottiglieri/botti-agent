---
feature: datalog-detectors
repo: salvatorebottiglieri/botti-agent
branch: feat-122-datalog-detectors
tracker: #122
---

# Datalog rules as symbolic pattern detectors

> Tracker: issue #122. Owner: the published issue carries the design; the first half is its
> transcription into the workflow's spec, so the harness can judge the phases. The second half
> (`# The subsystem, as built`) is the current truth for the detectors and is updated in place.

## Problem Statement

The Learning module says "pattern score = 0.87" and nothing can explain why. A detector that cites the facts that support it turns a score into an explainable pattern, which is what the memory context and the Recommender need.

## Solution

A rule catalogue evaluated by the existing PyDatalog engine over the fact store: rules are data, detectors read facts, emit `pattern.detected` with the supporting fact ids. Distinct from ADR-0007/#27–29 (concept validation) and from the learned-rule system (`src/cortex/rules`, ADR-0020).

## User Stories

1. As the user, I can see why Cortex thinks a pattern exists, with the facts that support it.
2. As the maintainer, adding a detector is adding a `.dl`-style rule, not a code path.

## Premises

Measured on 2026-12-09 against `origin/develop@af2bb49` by the coordinator, reading the named files.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The PyDatalog engine exists, is process-global, and is serialised by a lock | `grep -n "class .*Engine\|_ENGINE_LOCK" src/cortex/validation/logic_engine.py` | `logic_engine.py:229` `class LogicEngine`; `:36` `_ENGINE_LOCK = threading.RLock()` | Confirmed |
| P2 | Facts are read through one seam | `grep -n "def list_facts" src/cortex/memory/fact_store.py` | `fact_store.py:188`: `async def list_facts(self, session_id, fact_type=None) -> list[Fact]` | Confirmed |
| P3 | The event bus publishes domain events with `publish` | `grep -n "async def publish" src/cortex/events/bus.py` | `bus.py:156`: `async def publish(self, event: BaseEvent) -> None` | Confirmed |
| P4 | `src/cortex/rules` is the learned-rule system (LLM-derived rules), not a detector catalogue | `head -25 docs/specs/rule-system.md` | the spec states rules are the fourth dimension of the context bundle, built from feedback (`src/cortex/rules/`) | Confirmed |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the published issue #122 is the design; the spec transcribes it and falsifies its premises above |
| 2 · Product review | skip | no UI |
| 3 · System architecture | run | new module placement against the boundary contracts (ADR-0022/0023) and a new event payload |
| 4 · Tickets | run | the issue is the single ticket |
| 5 · Program design | run | new signatures, a rule format and a detector loop |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

Model skipped — no flow, no interaction, no new lifecycle entity: a detector emits events over existing facts.

## Tickets

- #122 — Datalog rules as symbolic pattern detectors (single ticket; this issue). Blocked by: none.

## Delivery

- #122 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/201 · Model: n/a — no new state machine or lifecycle entity · Mutation: none — no migration, no new table; the rules are files under `src/cortex/learning/patterns/rules/`

---

# The subsystem, as built

> **Status: implemented (#122).** The sections below are the current truth for the
> detectors — the rule format, the projection, the payload and the invariants. Rationale and
> rejected alternatives: `docs/adr/0025-datalog-pattern-detectors.md`. Vocabulary:
> `CONTEXT.md` (`## Patterns`). Engine: ADR-0007, `cortex.validation.LogicEngine`.
> **Update this half whenever a rule format, a projector or a payload field changes.**
>
> Not to be confused with the **learned rules** (`cortex.rules`, ADR-0020,
> [`rule-system.md`](rule-system.md)): those are prescriptions scored by the outcomes of their
> uses. A **pattern rule** is a declarative query over facts that fires or does not, and every
> firing cites the facts that support it.

## Pieces

| Piece | Path | Role |
|---|---|---|
| Catalogue | `src/cortex/learning/patterns/catalogue.py` | `PatternRule`, `load_catalogue(directory)`, `builtin_catalogue()`, `validate_rule(engine, rule)`, `RuleCatalogueError` |
| Rules (data) | `src/cortex/learning/patterns/rules/*.dl` | One rule per file: header + one Datalog clause |
| Projection | `src/cortex/learning/patterns/projection.py` | `Fact` → ground atoms, with occurrence order and value bands; `PROJECTABLE_PREDICATES`, `PROJECTED_FACT_TYPES` |
| Detector | `src/cortex/learning/patterns/detector.py` | `PatternDetector.scan` / `.scan_and_emit`, `PatternMatch` |
| Engine | `src/cortex/validation/logic_engine.py` | `evaluate_rule(facts, rule)`, `ground_atom(...)`, `rule_shape(rule)` (published by `cortex.validation`) |

`cortex.learning` publishes `PatternDetector`, `PatternMatch`, `PatternRule`,
`builtin_catalogue` and `PROJECTED_FACT_TYPES` through its package `__init__` (its door,
ADR-0023). `load_catalogue`, `validate_rule` and `RuleCatalogueError` are reached from
`cortex.learning.patterns`, which the composition root and the tests may import directly.

## Rule file format

```
# name: recurring_payment
# description: The user pays the same merchant a similar amount at least three times in ninety days.
# window_days: 90
# output: merchant, amount_band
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
- **Every body predicate must be projectable** (`PROJECTABLE_PREDICATES`): a rule that names a
  predicate no projector emits could never fire, so it is refused at load rather than sitting
  silently dead. Rule-to-rule composition is not supported.
- No rule subsumption, priority or conflict resolution: two rules that both fire both emit. A
  rule that must not fire in some situation says so by not matching.

## Projection

The projection is where the powers the rule language lacks live. One row of `_PROJECTORS` per
fact type; a rule over a fact type that has no projector cannot see it.

| Predicate | Atom | Source fact | Notes |
|---|---|---|---|
| `payment` | `payment(merchant, amount_band, occurrence, fact_id)` | `FactType.PAYMENT` | merchant from `payload.merchant_name`/`payload.merchant`, else the `symbolic_repr` suffix; amount band from `payload.amount` at 0.1 precision; occurrence ordered by `(created_at, id)` per (merchant, band) |
| `location` | `location(place, occurrence, fact_id)` | `FactType.LOCATION` | place from `payload.place`, else the `symbolic_repr` suffix; occurrence per place |

- The detector passes only active facts inside the rule's window; the projection does not
  re-filter.
- A fact that cannot produce its columns (no merchant, no numeric amount, no place) is skipped.
- Values are sanitised by `ground_atom`; the fact id is always the last argument, which is what
  makes the answer self-explaining.
- **Occurrence order is the whole trick.** "At least three times" is written as three conjuncts
  on occurrences `1`, `2`, `3`; there is no counter, so the rule needs no aggregation. The order
  is deterministic (`created_at`, then id), so two scans of the same facts cite the same facts.
  A fact id repeated inside one answer, or an id that is not in the window, makes the answer
  unexplainable and the detector discards it.

## The detector

`PatternDetector(rules, engine, *, emitter=None, clock=utcnow)` runs `validate_rule` on every
rule at construction, so a bad catalogue fails at wiring time, not at the first scan.

`scan(facts) -> list[PatternMatch]` — pure and synchronous. For each rule it (1) filters to
active facts inside the rule's window, (2) projects them, (3) evaluates the rule, (4) maps each
answer's leading arguments to `values` and the rest to `Fact`s, and (5) sets confidence to the
minimum of the cited facts' confidences. Order is rule order, then the engine's sorted answers.

`async scan_and_emit(facts) -> list[PatternMatch]` — scans, publishes the matches that were not
announced by the previous scan, and returns the ones it published. The remembered set is
replaced by what each scan found, so a pattern is news when it appears and news again when it
comes back; it is in memory only, so a restart announces the current patterns once more.

## `pattern.detected` payload

| Field | Type | Meaning |
|---|---|---|
| `rule` | `str` | The rule name (the `.dl` file stem) |
| `description` | `str` | The rule file's description |
| `values` | `dict[str, str]` | The head's leading arguments, named by `output` (a band is a band: `amount_band` is the quantised value, not the paid amount) |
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
| `recurring_payment` | 90 days | merchant, amount_band | The same merchant at the same amount band at least three times — a subscription |
| `routine_place` | 30 days | place | The same place at least three times — a routine |

## Wiring

`main.initialize_app` builds the detector with `builtin_catalogue()`, one `LogicEngine` and
`EventEmitter(bus, "learning")`, and starts `_pattern_scan_loop`: every
`PATTERN_SCAN_INTERVAL_SECONDS` (3600) it reads the most recent
`PATTERN_SCAN_FACT_LIMIT` (500) active facts **of each projected fact type**
(`PROJECTED_FACT_TYPES`, so a high-volume type cannot crowd the others out) and calls
`scan_and_emit`. A failure is logged and costs one interval. The task is cancelled in
`CortexApp.shutdown`.

## Invariants

| # | Invariant | Broken by |
|---|---|---|
| P1 | No detection on a fact outside the rule's window | filtering after projection, or a per-rule window read from the clause |
| P2 | Every emitted pattern cites at least one fact, and every cited fact exists, is active and is inside the window | removing the head-layout check, or the id round-trip guard |
| P3 | Adding a rule needs no change to the detector loop | a rule-specific branch in `detector.py`, or a body predicate the projection does not emit |
| P4 | A rule is data, never code | accepting clauses outside the strict grammar, or arithmetic in a clause |
| P5 | Confidence is the minimum of the cited facts' confidences | switching to an average without updating this table |
| P6 | A pattern is announced once while it stays detected, and again when it returns | dropping the signature set, making the signature include fact ids, or never pruning stale signatures |
| P7 | A body predicate is one the projection emits | loading a catalogue without `validate_rule`, or adding a rule before its projector |
