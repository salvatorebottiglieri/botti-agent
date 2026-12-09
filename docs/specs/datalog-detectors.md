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

## System Architecture

> Phase 3 of the workflow. Contracts and boundaries only; the diagrams are in `## Sequence`.
> Decision and rejected alternatives: `docs/adr/0025-datalog-pattern-detectors.md`.
> Deployment: one process, no service, no endpoint, no stored data.

### Classification

The feature adds one background interaction — a scheduled scan reads facts, evaluates a rule,
publishes an event — plus a data format (the rule file) and an event schema. It adds no
endpoint, no table and no state machine: the detector is stateless and a scan is idempotent
over the same facts. The artifacts that apply are the call contracts below, the event payload,
the module-map diff and the system invariants.

### Components and contracts

| Component | Where | Call contract | Caller |
|---|---|---|---|
| Catalogue loader | `cortex.learning.patterns.catalogue` | `load_catalogue(directory) -> tuple[PatternRule, ...]` | the composition root at startup |
| Projection | `cortex.learning.patterns.projection` | `project_facts(facts) -> list[str]` (ground atoms) | the detector, per rule |
| Detector | `cortex.learning.patterns.detector` | `scan(facts) -> list[PatternMatch]`, `scan_and_emit(facts) -> list[PatternMatch]` | the scan loop |
| Logic engine | `cortex.validation.LogicEngine` | `evaluate_rule(facts, rule) -> list[tuple[str, ...]]`, plus `rule_shape`, `ground_atom` | the detector and the catalogue |
| Fact read | `cortex.memory.interfaces.FactRepository` | `get_by_type(fact_type, *, limit, active_only) -> list[Fact]` | the scan loop |
| Event bus | `cortex.events` | `EventEmitter.emit("pattern.detected", payload, salience=…)` | the detector |

```text
load_catalogue(directory: Path) -> tuple[PatternRule, ...]
  in:    a directory of *.dl files
  out:   the rules in file-name order; each with name, description, window_days, output, clause
  exits: ok | RuleCatalogueError — bad header, name ≠ file stem, non-positive window,
         empty/duplicate output, clause outside the strict grammar, a body predicate no
         projector emits, no head argument left for a fact id
  side effects: none; each clause is validated by the engine once at load

project_facts(facts: Sequence[Fact]) -> list[str]
  in:    active facts already filtered to a rule's window
  out:   one ground atom per projectable fact, group order then (created_at, id) order
  exits: ok | ok with skipped facts (no merchant, non-numeric amount, no place)
  pure, no I/O; the fact id is always the atom's last argument

evaluate_rule(facts: Sequence[str], rule: str) -> list[tuple[str, ...]]
  in:    ground atoms (as ground_atom produces) and one rule clause
  out:   the ground answers of the rule's head, sorted and duplicate-free
  exits: ok | ok empty | ValueError — a fact not ground, a rule outside the grammar, a head
         variable the body cannot bind, or a program PyDatalog refuses (SystemExit included)
  side effects: holds the process-global engine lock; clears the PyDatalog session before and
         after, so one call cannot see another's program

scan(facts: Sequence[Fact]) -> list[PatternMatch]
  in:    the facts the scan read; each rule filters them to its own window
  out:   rule order, then the engine's sorted answers; facts in head order, confidence = min
  exits: ok | ok empty; no exception by design — every rule was validated at construction
  pure; no I/O

scan_and_emit(facts: Sequence[Fact]) -> list[PatternMatch]
  out:   the matches published by this scan (an unchanged pattern is silent)
  exits: ok (published) | ok empty | ok with the emit failure swallowed and logged by
         EventEmitter — the detector never raises because the bus is down
  side effects: publishes pattern.detected; replaces the in-memory announced set
```

**Published interface (the door).** `cortex.learning.__init__` publishes `PatternDetector`,
`PatternMatch`, `PatternRule`, `builtin_catalogue` and `PROJECTED_FACT_TYPES`; the composition
root and the tests may also import `cortex.learning.patterns` (ADR-0023: the root builds the
concretes, tests may reach in). No other module imports the sub-package.

### Module map

No module is created. `learning` grows a sub-package and two downward edges; both are already
legal in the enforced order (ADR-0022, group 6 to group 6, acyclic):

| Module | Bounded context (`CONTEXT.md`) | Published interface (diff) | Owns (stored data) | Depends on (diff) | Publishes events |
|---|---|---|---|---|---|
| `learning` | Pattern detector (+ the ESN, ADR-0001) | `+` `PatternDetector`, `PatternMatch`, `PatternRule`, `builtin_catalogue`, `PROJECTED_FACT_TYPES` | — (the rules are files in the package; facts belong to `memory`) | `+` `validation` (the engine), `+` `memory` (`Fact`, `FactType`), `events` | `pattern.detected` (after the scan; subscribers run after the publish, best-effort, no transaction) |
| `validation` | Symbolic consistency (ADR-0007) | `+` `RuleShape`, `ground_atom`; `LogicEngine` gains `evaluate_rule`, `rule_shape` | — | `memory` (unchanged) | unchanged |
| `memory` | Fact + evidence | unchanged (read-only use) | `facts`, `evidence` | unchanged | unchanged |
| `main` | Composition root | — | — | `+` `learning` | — |

```mermaid
flowchart LR
  main --> learning
  main --> memory
  learning --> validation
  learning --> memory
  learning --> events
```

No `protected` contract is added (ADR-0023 lists five door modules; `learning` is not one),
and the enforced order gains no entry: the two new edges go down to the same group and close no
cycle — `uv run lint-imports` is the check, and it stayed at 10 contracts kept.

### Data model

No stored data. Two schemas are added, both in `# The subsystem, as built`:
`## Rule file format` (the `.dl` file: header keys plus one Datalog clause) and
`## pattern.detected payload` (the event schema an external consumer would read). The event is
the feature's external contract: adding, renaming or removing a payload field is a wire change.

### System invariants

Every row is a law of the feature or a law of the module map (modular-monolith), with the check
that fails when it breaks and the test that pins it. `[prompt — no mechanical check]` marks the
module laws ADR-0023 defers to review (it keeps `tests/` outside the contracts).

| Invariant (law) | Negation → the check that fails | Verified in |
|---|---|---|
| A rule never sees a fact older than its own `window_days` | three charges at 100/95/91 days with a 90-day window still produce a match | `tests/learning/test_pattern_detector.py::test_a_rule_does_not_see_a_fact_outside_its_window` |
| Every emitted pattern cites at least one active, in-window fact; a rule with no room for a fact id is refused at load, and a head argument outside `output` must name a fact | a match is emitted whose head value is not a fact id (a mis-declared `output`), or a rule with `output` covering the whole head loads | `tests/learning/test_pattern_detector.py::test_a_recurring_payment_is_detected_and_cites_its_facts`, `tests/learning/test_pattern_catalogue.py::test_a_head_layout_without_room_for_a_fact_id_is_refused` |
| A rule is data, never code: only the strict Datalog subset loads | a clause naming a Python builtin, a comparison or arithmetic is accepted | `tests/learning/test_pattern_catalogue.py::test_a_rule_outside_the_strict_grammar_is_refused`, `tests/validation/test_logic_engine_evaluate.py::test_a_rule_outside_the_strict_grammar_is_refused` |
| A rule body names only predicates a projector emits | a rule over an unprojected predicate loads and silently never fires | `tests/learning/test_pattern_catalogue.py::test_a_body_predicate_no_projector_emits_is_refused` |
| Adding a rule is adding a file: the detector loop does not change | a new `.dl` over a projected predicate needs a code edit, or does not fire | `tests/learning/test_pattern_detector.py::test_a_new_rule_file_is_a_new_pattern_with_no_loop_change` |
| A pattern's confidence is the weakest cited fact's confidence | the average (or the first fact) is reported instead | `tests/learning/test_pattern_detector.py::test_confidence_is_the_weakest_supporting_fact` |
| A pattern is announced when it appears and when it returns; an unchanged pattern is silent | every scan re-emits, or a returning pattern is never announced again | `tests/learning/test_pattern_detector.py::test_a_pattern_is_announced_once_while_it_stays_detected`, `tests/learning/test_pattern_detector.py::test_a_pattern_that_disappears_and_returns_is_news_again` |
| The payload explains the pattern: rule, values, window, fact ids, the cited facts, the clause, the timestamp | an emitted payload lacks a field, or presents an amount band as the amount the user paid | `tests/learning/test_pattern_detector.py::test_the_event_payload_is_explainable` |
| The scan reads the most recent facts of each projected fact type | one recency query across all types lets a high-volume type evict every payment | `tests/unit/test_main_wiring.py::test_the_pattern_scan_reads_each_projected_fact_type` |
| A failed scan costs one interval and never kills the loop | a repository or detector error ends the background task | `tests/unit/test_main_wiring.py::test_the_pattern_scan_logs_and_survives_a_failed_read` |
| Module law 1: one module, one bounded context — detection lives in `learning` | detection logic appears in a second module | `tests/unit/test_module_boundaries.py` (module map, review) |
| Module law 2: other modules depend only on `learning`'s door | a module imports `cortex.learning.patterns` | `[prompt — no mechanical check]` — review of `docs/specs/architecture.md` (published interface) |
| Module law 3: stored data belongs to `memory`; the detectors store nothing | a pattern, a rule or a scan state is written to a table | `[prompt — no mechanical check]` — review of `src/cortex/learning/patterns/` (no DB import) |
| Module law 4: the module graph is acyclic and every edge is declared | an upward or cyclic import between `learning`, `validation`, `memory` | `tests/unit/test_module_boundaries.py::test_whole_map_contracts_carry_no_exception_list` (the `layers`/`acyclic_siblings` contracts) |
| Module law 5: call for an answer, event for a reaction | the detector writes a fact instead of publishing, or subscribers run inside a transaction | `tests/learning/test_pattern_detector.py::test_the_event_payload_is_explainable` (published on the bus, after the scan) |
| Module law 6: the shared kernel imports no module | `cortex.shared` gains a runtime import, or a pattern type moves into it | `tests/unit/test_module_boundaries.py::test_the_shared_kernel_imports_no_module` |
| Module law 7: a module's tests exercise it through its published interface | a test drives the detector through a private seam while the door is untested | `[prompt — no mechanical check]` — review; ADR-0023 keeps `tests/` outside the contracts |

## Sequence

The one interaction: the scheduled scan. The rule catalogue is loaded once, at wiring time.

```mermaid
sequenceDiagram
  autonumber
  participant Root as main (composition root)
  participant Repo as memory.FactRepository
  participant Det as PatternDetector
  participant Eng as validation.LogicEngine
  participant Bus as events.EventBus

  Note over Root: startup
  Root->>Det: PatternDetector(builtin_catalogue(), LogicEngine(), emitter)
  Det->>Eng: rule_shape / evaluate_rule([], rule) per rule
  Eng-->>Det: shape or ValueError (catalogue refused)

  loop every PATTERN_SCAN_INTERVAL_SECONDS
    Root->>Repo: get_by_type(type, limit=500) for each projected type
    Repo-->>Root: active facts
    Root->>Det: scan_and_emit(facts)
    loop each rule, in catalogue order
      Det->>Det: filter to created_at >= now - window_days
      Det->>Det: project(window) -> ground atoms
      Det->>Eng: evaluate_rule(atoms, rule)
      Eng-->>Det: sorted ground answers
      Det->>Det: map ids to facts, min(confidence), build PatternMatch
    end
    Det->>Bus: emit pattern.detected (payload, salience=confidence) for new signatures
  end
```

## Program Design

_CLASSIFY: feature — new package, new functions, a new data format and event schema, new
background control flow._

The machine part of the design — call stack, file tree, signatures, data flow, one contract per
call with its four exits, the premises and the owner-signed decisions — lives on the branch at
`docs/design/datalog-detectors.md`. `python3 guards/check_design.py docs/design/datalog-detectors.md .`
exits **0**: 11 signatures `compatible`, coherence clean, every dispatchable exit placed, no
external frontier.

### Call-stack tree

```diff
 main.initialize_app
+  PatternDetector(builtin_catalogue(), LogicEngine(), emitter)
+    catalogue.validate_rule(rule)            per rule, at construction
+      LogicEngine.rule_shape(clause)
+      LogicEngine.evaluate_rule([], clause)
+
 main._pattern_scan_loop                       hourly background task
+  FactRepository.get_by_type(type, limit)     one read per projected fact type
+  PatternDetector.scan_and_emit(facts)
+    PatternDetector.scan(facts)               per rule: filter -> project -> evaluate -> match
+      projection.project_facts(window)
+      LogicEngine.evaluate_rule(atoms, clause)
+      PatternDetector._match(answer)          answers -> PatternMatch (min confidence)
+    EventEmitter.emit(pattern.detected, payload, salience=confidence)
```

### File-tree diff

```diff
 src/cortex
 ├── learning
 │   ├── __init__.py                      ~ door: + PatternDetector, PatternMatch, PatternRule,
 │                                          builtin_catalogue, PROJECTED_FACT_TYPES
 │   └── patterns                         + NEW package
 │       ├── __init__.py                  + sub-package door
 │       ├── catalogue.py                 + PatternRule, load_catalogue, builtin_catalogue,
 │                                          validate_rule, RuleCatalogueError
 │       ├── projection.py                + project_facts; the projector table and its two
 │                                          derived constants
 │       ├── detector.py                  + PatternDetector, PatternMatch
 │       └── rules
 │           ├── recurring_payment.dl     + data — one rule, no code
 │           └── routine_place.dl         + data — one rule, no code
 ├── validation
 │   ├── __init__.py                      ~ door: + RuleShape, ground_atom
 │   └── logic_engine.py                  ~ + ground_atom, evaluate_rule, rule_shape
 └── main.py                              ~ + the detector and the hourly scan task
```

### Type signatures

```python
# src/cortex/learning/patterns/catalogue.py
def load_catalogue(directory: Path) -> tuple[PatternRule, ...]
def builtin_catalogue() -> tuple[PatternRule, ...]
def validate_rule(engine: LogicEngine, rule: PatternRule) -> None

# src/cortex/learning/patterns/projection.py
def project_facts(facts: Sequence[Fact]) -> list[str]
def amount_band(amount: object) -> str | None

# src/cortex/learning/patterns/detector.py
class PatternDetector:
    def __init__(self, rules: Sequence[PatternRule], engine: LogicEngine, *,
                 emitter: EventEmitter | None = None,
                 clock: Callable[[], datetime] = _utcnow) -> None
    def scan(self, facts: Sequence[Fact]) -> list[PatternMatch]
    async def scan_and_emit(self, facts: Sequence[Fact]) -> list[PatternMatch]

# src/cortex/validation/logic_engine.py   (published by cortex.validation)
def ground_atom(predicate: str, *values: object) -> str
class LogicEngine:
    def evaluate_rule(self, facts: list[str], rule: str) -> list[tuple[str, ...]]
    def rule_shape(self, rule: str) -> RuleShape

# src/cortex/main.py
async def _pattern_scan_loop(detector: Any, fact_repository: Any) -> None
```

### Contracts and their exits

| Contract | Four exits |
|---|---|
| `load_catalogue` → `validate_rule` | returns the rules · no `.dl` file → empty tuple (the root wires a detector with no rule) · `RuleCatalogueError` prefixed per file, startup fails · no effect |
| `validate_rule` → `rule_shape` | returns `RuleShape` · cannot be absent (parses or raises) · `RuleCatalogueError` wraps the engine's `ValueError` · no effect |
| `validate_rule` → `evaluate_rule` | empty answers over no facts (a load check) · cannot be absent · `RuleCatalogueError` · asserts and clears the global PyDatalog session |
| `PatternDetector.__init__` → `validate_rule` | returns `None` per rule · cannot be absent (no rule skipped) · `RuleCatalogueError` fails startup · no effect |
| `scan_and_emit` → `scan` | returns matches · empty list = nothing matched · cannot raise (rules validated at construction) · pure |
| `scan` → `project_facts` | returns atoms · a fact without merchant/amount/place is skipped · cannot raise (sanitised formatting) · pure |
| `scan` → `evaluate_rule` | returns ground answers · empty list = no match · cannot raise (validated rule) · clears the session |
| `scan_and_emit` → `EventEmitter.emit` | returns `None` · no bus → still returns the match · publish failure swallowed and logged · publishes `pattern.detected` |
| `_pattern_scan_loop` → `FactRepository.get_by_type` | returns facts · empty list · database exception caught by the loop's `except`, one interval lost · one SELECT per type |
| `_pattern_scan_loop` → `scan_and_emit` | returns matches (discarded: events are the output) · empty list = nothing new · any exception caught, one interval lost · publishes |

### Premises

- PyDatalog is process-global and not re-entrant → **confirmed**
  (`src/cortex/validation/logic_engine.py:36`, one lock, session cleared per call).
- `FactRepository` exposes a per-type, limited, active-only read → **confirmed**
  (`src/cortex/memory/interfaces.py:135`).
- A bounded scan is cheap enough to run hourly → **confirmed** (measured 2026-12-09: 500 synthetic
  facts, 54 matches, 194 ms).
- Publishing cannot fail the scan: the bus tolerates no subscriber, the emitter swallows errors →
  **confirmed** (`src/cortex/events/emitter.py:47`).

## Decision — The detectors live in `learning/patterns`, not in `cortex.rules`

- **Choice**: `src/cortex/learning/patterns/` with the rule files under `patterns/rules/`; no new
  top-level module, no new `protected` contract. `cortex.rules` stays the learned-rule system
  (ADR-0020).
- **Alternatives rejected**: `cortex.rules` — two concepts under one module name, and the
  learned-rule module is scored, staged, user-approved state, not a query; a new `cortex.patterns`
  module — a layer entry, a `protected` contract and a module-map row for a subsystem whose only
  producer and consumer are in `learning`; `learning/rules/` (the issue's illustrative path) — a
  second thing called "rules" in the tree.
- **Consequences**: `learning` gains two downward edges (`⇒ validation`, `⇒ memory`, both legal
  and acyclic in ADR-0022's group 6), publishes five names through its door, and remains outside
  ADR-0023's five protected modules (a `learning` contract is its own ticket).
- **Owner sign-off**: 2026-12-09 — "Name collision, decide and document: `src/cortex/rules` is the
  learned-rule system (ADR-0020, LLM-derived rules) — this issue's detectors are a different
  concern (symbolic pattern detectors deriving patterns from facts). Put them where the module
  boundaries allow (ADR-0022/0023, the import-linter contracts in pyproject.toml) and record the
  decision in the commit message / a short note; do not duplicate or fork the LogicEngine."

## Decision — A rule is a `.dl` file in the strict grammar, evaluated by the existing engine

- **Choice**: one rule per `.dl` file — a `# key: value` header (`name`, `description`,
  `window_days`, `output`) and one Datalog clause in the subset `LogicEngine` already parses; the
  engine gains `evaluate_rule`/`rule_shape`/`ground_atom` rather than a second wrapper.
- **Alternatives rejected**: full Prolog handed to `pyParser` (aggregations and comparisons, as
  the research note sketches) — a data file becomes executable Python, the failure ADR-0007's
  strict parser exists to prevent; a forked PyDatalog engine in `learning` — two parsers, two
  sanitisation rules; rules in code — the issue requires adding a rule to need no loop change.
- **Consequences**: a rule cannot compare, negate or aggregate; the missing power is one projector
  row (Python) per fact type, which is reviewable code. Adding a rule over a projected predicate
  is one file; a rule over a new fact type needs a projector.
- **Owner sign-off**: 2026-12-09 — "Scope to the issue's acceptance criteria: one real detector
  proving the shape, rules as data (adding a rule needs no change to the detector loop),
  explainable `pattern.detected` payloads with supporting fact ids, no detection outside the rule
  window. No new dependency (pydatalog is already there). No drive-by refactors."

## Decision — The `pattern.detected` payload is the feature's wire contract

- **Choice**: `rule`, `description`, `values` (output names; an amount is `amount_band`),
  `confidence` (min of the cited facts), `window_days`, `fact_ids`, `facts` (id, type, natural
  language, confidence), `derivation` (the clause), `detected_at`; published with
  `source_module="learning"`, `session_id=None`, `salience=confidence`.
- **Alternatives rejected**: only a score (the reservoir's readout already does that, and the
  issue exists because it is unexplainable); only the fact ids (a consumer would rebuild the
  values, a second matching implementation); a `Fact` or `Concept` per pattern instead of an event
  — the scan would then read its own output, and no consumer writes patterns to memory.
- **Consequences**: adding, renaming or removing a field is a wire change; the event is published
  after the scan, best effort, no transaction, no outbox; a consumer that needs the pattern in
  memory would have to subscribe.
- **Owner sign-off**: 2026-12-09 — "explainable `pattern.detected` payloads with supporting fact
  ids, no detection outside the rule window".

## Decision — The scan is periodic and bounded per projected fact type

- **Choice**: an hourly background task (`PATTERN_SCAN_INTERVAL_SECONDS = 3600`, the evidence
  sweep's cadence) reads the most recent `PATTERN_SCAN_FACT_LIMIT = 500` active facts **of each
  projected type**, then each rule narrows to its own window.
- **Alternatives rejected**: evaluate the whole catalogue on every fact write — the fact store
  writes on every sensory event, and a full evaluation per write is the cost the research note
  warns about; one `get_recent` across all types — a high-volume type (activity, conversation
  facts) would evict the payments, so `recurring_payment` could never fire in production; an
  on-demand scan only when someone asks — `pattern.detected` would then be a request's side
  effect, and nothing asks yet.
- **Consequences**: a pattern is news up to an hour late; a fact older than the horizon (500 of
  its type) is invisible even inside its rule's window; a failure costs one interval and is not
  retried sooner; the announced set is in memory, so a restart re-announces.
- **Owner sign-off**: 2026-12-09 — "Wire it into the production composition root
  (src/cortex/main.py) or the module's published interface so it is reachable, not a library
  nobody calls."

## External fixtures

None: the tests build `Fact` objects in code and call the PyDatalog library directly; no fixture
stands in for a system the repo does not own.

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
  A head argument outside `output` that does not name a fact in the window (a mis-declared
  `output` leaves a value where an id is expected) makes the answer unexplainable and the
  detector discards it.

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
