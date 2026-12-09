# Program design — Datalog pattern detectors (#122)

_CLASSIFY: feature — new package, new functions, new data format and event schema, new
background control flow._

Shape of the change, as built. The spec is `docs/specs/datalog-detectors.md`; the decision is
`docs/adr/0025-datalog-pattern-detectors.md`. The machine part is the `json design` block at the
bottom: call stack, file tree, signatures, data flow, and one contract per call with its exits.

## Call stack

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

## File tree

```diff
 src/cortex
 ├── learning
 │   ├── __init__.py                      ~ door: + PatternDetector, PatternMatch, PatternRule,
 │                                          builtin_catalogue, PROJECTED_FACT_TYPES
 │   └── patterns                         + NEW package
 │       ├── __init__.py                  + sub-package door
 │       ├── catalogue.py                 + PatternRule, load_catalogue, builtin_catalogue,
 │                                          validate_rule, RuleCatalogueError
 │       ├── projection.py                + project_facts; PROJECTABLE_PREDICATES,
 │                                          PROJECTED_FACT_TYPES, the projector table
 │       ├── detector.py                  + PatternDetector, PatternMatch
 │       └── rules
 │           ├── recurring_payment.dl     + data — one rule, no code
 │           └── routine_place.dl         + data — one rule, no code
 ├── validation
 │   ├── __init__.py                      ~ door: + RuleShape, ground_atom
 │   └── logic_engine.py                  ~ + ground_atom, evaluate_rule, rule_shape
 └── main.py                              ~ + the detector and the hourly scan task
```

## Type signatures

```python
# src/cortex/learning/patterns/catalogue.py
def load_catalogue(directory: Path) -> tuple[PatternRule, ...]
def builtin_catalogue() -> tuple[PatternRule, ...]
def validate_rule(engine: LogicEngine, rule: PatternRule) -> None

@dataclass(frozen=True)
class PatternRule:
    name: str
    description: str
    window_days: int
    output: tuple[str, ...]
    clause: str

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

@dataclass(frozen=True)
class PatternMatch:
    rule: str
    description: str
    values: dict[str, str]
    facts: tuple[Fact, ...]
    confidence: float
    window_days: int
    derivation: str
    detected_at: datetime
    def fact_ids(self) -> tuple[UUID, ...]       # property
    def signature(self) -> str
    def to_payload(self) -> dict[str, Any]

# src/cortex/validation/logic_engine.py   (published by cortex.validation)
def ground_atom(predicate: str, *values: object) -> str
class LogicEngine:
    def evaluate_rule(self, facts: list[str], rule: str) -> list[tuple[str, ...]]
    def rule_shape(self, rule: str) -> RuleShape

@dataclass(frozen=True)
class RuleShape:
    predicate: str
    arity: int
    body_predicates: tuple[str, ...]

# src/cortex/main.py
async def _pattern_scan_loop(detector: Any, fact_repository: Any) -> None
```

## Data flow

```mermaid
flowchart LR
  facts[Fact rows, per projected type] --> scan[PatternDetector.scan]
  scan -->|window per rule| project[project_facts]
  project -->|ground atoms| engine[LogicEngine.evaluate_rule]
  engine -->|ground answers| match[PatternMatch]
  match -->|new signature| emit[EventEmitter.emit]
  emit --> bus[pattern.detected]
```

## A rule, as data

```
# name: recurring_payment
# description: …
# window_days: 90
# output: merchant, amount_band
recurring_payment(Merchant, Amount, First, Second, Third) <=
    payment(Merchant, Amount, 1, First) &
    payment(Merchant, Amount, 2, Second) &
    payment(Merchant, Amount, 3, Third)
```

The projection emits `payment(merchant, amount_band, occurrence, fact_id)`: the occurrence index
is the counter Datalog cannot write, the band is the tolerance it cannot compare, and the fact id
is the provenance. The head's arguments after `output` must name facts in the window; an answer
that does not is discarded rather than emitted unexplained. A new rule over a projected predicate is a new file; a new predicate is a row
in `_PROJECTORS`.

## Premises

- **Premise**: PyDatalog's database is process-global and not re-entrant, so `evaluate_rule` must
  hold one lock and clear its session per call.
  - verdict: confirmed
  - evidence: `src/cortex/validation/logic_engine.py:36` (`_ENGINE_LOCK = threading.RLock()`) and
    the existing `load_facts`/`validate_derivation` path, which already clears per validation.
- **Premise**: `FactRepository` can be read per fact type with a limit, active only, without a
  new repository method.
  - verdict: confirmed
  - evidence: `src/cortex/memory/interfaces.py:135` (`get_by_type(fact_type, *, limit=50,
    active_only=True)`); the Postgres implementation filters `retracted_at IS NULL`.
- **Premise**: a scan of the bounded fact horizon is cheap enough for an hourly background task.
  - verdict: confirmed
  - evidence: measured 2026-12-09 on 500 synthetic facts (half payments, half locations, 54
    matches): 194 ms per scan, one core, in this workspace. The horizon is 500 per projected
    type, so two reads.
- **Premise**: publishing `pattern.detected` cannot fail the scan: the bus tolerates no
  subscribers and the emitter swallows publish errors.
  - verdict: confirmed
  - evidence: `src/cortex/events/emitter.py:47` (`except Exception` -> `logger.warning`).

## Decision — The detectors live in `learning/patterns`, not in `cortex.rules`

- **Choice**: `src/cortex/learning/patterns/` with the rule files under `patterns/rules/`; no new
  top-level module, no new `protected` contract. `cortex.rules` stays the learned-rule system
  (ADR-0020).
- **Alternatives rejected**: `cortex.rules` — two concepts under one module name, and the
  learned-rule module is scored, staged, user-approved state, not a query; a new
  `cortex.patterns` module — a layer entry, a `protected` contract and a module-map row for a
  subsystem whose only producer and consumer are in `learning`; `learning/rules/` (the issue's
  illustrative path) — a second thing called "rules" in the tree.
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
  is one file plus its data; a rule over a new fact type needs a projector.
- **Owner sign-off**: 2026-12-09 — "Scope to the issue's acceptance criteria: one real detector
  proving the shape, rules as data (adding a rule needs no change to the detector loop),
  explainable `pattern.detected` payloads with supporting fact ids, no detection outside the rule
  window. No new dependency (pydatalog is already there). No drive-by refactors."

## Decision — The `pattern.detected` payload is the feature's wire contract

- **Choice**: `rule`, `description`, `values` (output names; an amount is `amount_band`), `confidence`
  (min of the cited facts), `window_days`, `fact_ids`, `facts` (id, type, natural language,
  confidence), `derivation` (the clause), `detected_at`; published with
  `source_module="learning"`, `session_id=None`, `salience=confidence`.
- **Alternatives rejected**: only a score (the reservoir's readout already does that, and the
  issue exists because it is unexplainable); only the fact ids (a consumer would rebuild the
  values, a second matching implementation); a `Fact` or `Concept` per pattern instead of an event
  — the scan would then read its own output, and no consumer writes patterns to memory.
- **Consequences**: adding/renaming/removing a field is a wire change; the event is published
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

None. The tests build `Fact` objects in code; no fixture stands in for a system the repo does not
own (the PyDatalog library is called directly, not faked).

## Design

```json design
{
  "feature": "datalog-detectors",
  "call_stack": {
    "name": "main.initialize_app",
    "children": [
      {"name": "PatternDetector.__init__", "note": "validates every rule at construction",
       "children": [
         {"name": "catalogue.validate_rule", "note": "per rule",
          "children": [
            {"name": "LogicEngine.rule_shape", "note": "grammar + head/body", "children": []},
            {"name": "LogicEngine.evaluate_rule", "note": "load check over no facts", "children": []}
          ]}
       ]}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "src/cortex/learning/patterns/__init__.py", "note": "sub-package door"},
    {"kind": "add", "path": "src/cortex/learning/patterns/catalogue.py", "note": "the .dl loader and its validation"},
    {"kind": "add", "path": "src/cortex/learning/patterns/projection.py", "note": "Fact -> ground atoms; the projector table"},
    {"kind": "add", "path": "src/cortex/learning/patterns/detector.py", "note": "the one loop: window, provenance, dedupe, emit"},
    {"kind": "add", "path": "src/cortex/learning/patterns/rules/recurring_payment.dl", "note": "data: the subscription rule"},
    {"kind": "add", "path": "src/cortex/learning/patterns/rules/routine_place.dl", "note": "data: the routine-place rule"},
    {"kind": "mod", "path": "src/cortex/learning/__init__.py", "note": "the door publishes the pattern names"},
    {"kind": "mod", "path": "src/cortex/validation/__init__.py", "note": "the door publishes RuleShape and ground_atom"},
    {"kind": "mod", "path": "src/cortex/validation/logic_engine.py", "note": "the general rule seam on the existing engine"},
    {"kind": "mod", "path": "src/cortex/main.py", "note": "wires the detector and starts the scan task"}
  ],
  "signatures": [
    {"module": "src/cortex/learning/patterns/catalogue.py", "language": "python",
     "code": "def load_catalogue(directory: Path) -> tuple[PatternRule, ...]: ...\n\ndef validate_rule(engine: LogicEngine, rule: PatternRule) -> None: ..."},
    {"module": "src/cortex/learning/patterns/projection.py", "language": "python",
     "code": "def project_facts(facts: Sequence[Fact]) -> list[str]: ..."},
    {"module": "src/cortex/learning/patterns/detector.py", "language": "python",
     "code": "class PatternDetector:\n    def __init__(self, rules: Sequence[PatternRule], engine: LogicEngine, *, emitter: EventEmitter | None = None, clock: Callable[[], datetime] = _utcnow) -> None: ...\n\n    def scan(self, facts: Sequence[Fact]) -> list[PatternMatch]: ...\n\n    async def scan_and_emit(self, facts: Sequence[Fact]) -> list[PatternMatch]: ..."},
    {"module": "src/cortex/validation/logic_engine.py", "language": "python",
     "code": "class LogicEngine:\n    def evaluate_rule(self, facts: list[str], rule: str) -> list[tuple[str, ...]]: ...\n\n    def rule_shape(self, rule: str) -> RuleShape: ..."},
    {"module": "src/cortex/memory/interfaces.py", "language": "python",
     "code": "class FactRepository:\n    async def get_by_type(self, fact_type: FactType, *, limit: int = 50, active_only: bool = True) -> list[Fact]: ..."},
    {"module": "src/cortex/events/emitter.py", "language": "python",
     "code": "class EventEmitter:\n    async def emit(self, event_type: str, payload: dict[str, Any] | None = None, *, session_id: UUID | None = None, trace_id: str | None = None, salience: float = 0.5) -> None: ..."},
    {"module": "src/cortex/main.py", "language": "python",
     "code": "async def _pattern_scan_loop(detector: Any, fact_repository: Any) -> None: ..."}
  ],
  "data_flow": {
    "nodes": [
      {"id": "catalogue.load_catalogue", "module": "src/cortex/learning/patterns/catalogue.py", "kind": "keep"},
      {"id": "catalogue.validate_rule", "module": "src/cortex/learning/patterns/catalogue.py", "kind": "keep"},
      {"id": "engine.rule_shape", "module": "src/cortex/validation/logic_engine.py", "kind": "keep"},
      {"id": "engine.evaluate_rule", "module": "src/cortex/validation/logic_engine.py", "kind": "keep"},
      {"id": "detector.PatternDetector.__init__", "module": "src/cortex/learning/patterns/detector.py", "kind": "keep"},
      {"id": "detector.PatternDetector.scan", "module": "src/cortex/learning/patterns/detector.py", "kind": "keep"},
      {"id": "detector.PatternDetector.scan_and_emit", "module": "src/cortex/learning/patterns/detector.py", "kind": "keep"},
      {"id": "projection.project_facts", "module": "src/cortex/learning/patterns/projection.py", "kind": "keep"},
      {"id": "events.EventEmitter.emit", "module": "src/cortex/events/emitter.py", "kind": "keep"},
      {"id": "facts.FactRepository.get_by_type", "module": "src/cortex/memory/interfaces.py", "kind": "keep"},
      {"id": "main._pattern_scan_loop", "module": "src/cortex/main.py", "kind": "keep"}
    ],
    "edges": [
      {"from": "catalogue.load_catalogue", "to": "catalogue.validate_rule"},
      {"from": "catalogue.validate_rule", "to": "engine.rule_shape"},
      {"from": "catalogue.validate_rule", "to": "engine.evaluate_rule"},
      {"from": "detector.PatternDetector.__init__", "to": "catalogue.validate_rule"},
      {"from": "main._pattern_scan_loop", "to": "facts.FactRepository.get_by_type"},
      {"from": "main._pattern_scan_loop", "to": "detector.PatternDetector.scan_and_emit"},
      {"from": "detector.PatternDetector.scan_and_emit", "to": "detector.PatternDetector.scan"},
      {"from": "detector.PatternDetector.scan", "to": "projection.project_facts"},
      {"from": "detector.PatternDetector.scan", "to": "engine.evaluate_rule"},
      {"from": "detector.PatternDetector.scan_and_emit", "to": "events.EventEmitter.emit"}
    ]
  },
  "contracts": [
    {"site": "catalogue.load_catalogue", "callee": "catalogue.validate_rule",
     "exits": [
       {"kind": "returns", "type": "tuple[PatternRule, ...]", "handled_at": "src/cortex/learning/patterns/catalogue.py:52"},
       {"kind": "absent", "type": "none", "handled_at": "no .dl file in the directory returns an empty tuple; src/cortex/main.py:286 wires a detector with no rule, which scans nothing"},
       {"kind": "raises", "type": "RuleCatalogueError", "handled_at": "src/cortex/learning/patterns/catalogue.py:92 (prefixed with the file name, then propagated to main.py:286, where startup fails)"},
       {"kind": "effect", "type": "none", "handled_at": null}
     ]},
    {"site": "catalogue.validate_rule", "callee": "engine.rule_shape",
     "exits": [
       {"kind": "returns", "type": "RuleShape", "handled_at": "src/cortex/learning/patterns/catalogue.py:70"},
       {"kind": "absent", "type": "cannot be absent", "handled_at": "a clause either parses into a RuleShape or raises; src/cortex/validation/logic_engine.py:356"},
       {"kind": "raises", "type": "RuleCatalogueError", "handled_at": "src/cortex/learning/patterns/catalogue.py:74 (wraps the engine's ValueError)"},
       {"kind": "effect", "type": "none", "handled_at": null}
     ]},
    {"site": "catalogue.validate_rule", "callee": "engine.evaluate_rule",
     "exits": [
       {"kind": "returns", "type": "list[tuple[str, ...]]", "handled_at": "src/cortex/learning/patterns/catalogue.py:71 (result discarded: this is a load check)"},
       {"kind": "absent", "type": "empty list", "handled_at": "src/cortex/learning/patterns/catalogue.py:71 (no facts, so no answer; the call only proves the rule loads)"},
       {"kind": "raises", "type": "RuleCatalogueError", "handled_at": "src/cortex/learning/patterns/catalogue.py:74"},
       {"kind": "effect", "type": "asserts and clears the process-global PyDatalog session", "handled_at": "src/cortex/validation/logic_engine.py:336"}
     ]},
    {"site": "detector.PatternDetector.__init__", "callee": "catalogue.validate_rule",
     "exits": [
       {"kind": "returns", "type": "None", "handled_at": "src/cortex/learning/patterns/detector.py:113"},
       {"kind": "absent", "type": "cannot be absent", "handled_at": "the loop runs over every rule; none is skipped (src/cortex/learning/patterns/detector.py:112)"},
       {"kind": "raises", "type": "RuleCatalogueError", "handled_at": "src/cortex/main.py:286 (construction at startup fails loudly)"},
       {"kind": "effect", "type": "none", "handled_at": null}
     ]},
    {"site": "main._pattern_scan_loop", "callee": "facts.FactRepository.get_by_type",
     "exits": [
       {"kind": "returns", "type": "list[Fact]", "handled_at": "src/cortex/main.py:536"},
       {"kind": "absent", "type": "empty list", "handled_at": "src/cortex/main.py:540 (the scan runs over the other types' facts)"},
       {"kind": "raises", "type": "database exceptions", "handled_at": "src/cortex/main.py:541 (logged, the interval is lost)"},
       {"kind": "effect", "type": "one SELECT per projected fact type", "handled_at": "src/cortex/main.py:535"}
     ]},
    {"site": "main._pattern_scan_loop", "callee": "detector.PatternDetector.scan_and_emit",
     "exits": [
       {"kind": "returns", "type": "list[PatternMatch]", "handled_at": "src/cortex/main.py:540 (result discarded: the events are the output)"},
       {"kind": "absent", "type": "empty list", "handled_at": "src/cortex/main.py:543 (nothing new, the loop sleeps)"},
       {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/main.py:541 (logged, the interval is lost)"},
       {"kind": "effect", "type": "publishes pattern.detected", "handled_at": "src/cortex/learning/patterns/detector.py:184"}
     ]},
    {"site": "detector.PatternDetector.scan_and_emit", "callee": "detector.PatternDetector.scan",
     "exits": [
       {"kind": "returns", "type": "list[PatternMatch]", "handled_at": "src/cortex/learning/patterns/detector.py:169"},
       {"kind": "absent", "type": "empty list", "handled_at": "src/cortex/learning/patterns/detector.py:169 (an empty set of fresh matches means no event)"},
       {"kind": "raises", "type": "cannot raise", "handled_at": "every rule was validated in __init__ (src/cortex/learning/patterns/detector.py:112), so scan cannot see an invalid rule"},
       {"kind": "effect", "type": "none (pure)", "handled_at": null}
     ]},
    {"site": "detector.PatternDetector.scan", "callee": "projection.project_facts",
     "exits": [
       {"kind": "returns", "type": "list[str]", "handled_at": "src/cortex/learning/patterns/detector.py:124"},
       {"kind": "absent", "type": "facts without merchant, numeric amount or place", "handled_at": "src/cortex/learning/patterns/projection.py:49 (skipped, not an error)"},
       {"kind": "raises", "type": "cannot raise", "handled_at": "pure formatting of sanitised values through ground_atom: src/cortex/learning/patterns/projection.py:59"},
       {"kind": "effect", "type": "none (pure)", "handled_at": null}
     ]},
    {"site": "detector.PatternDetector.scan", "callee": "engine.evaluate_rule",
     "exits": [
       {"kind": "returns", "type": "list[tuple[str, ...]]", "handled_at": "src/cortex/learning/patterns/detector.py:124"},
       {"kind": "absent", "type": "empty list", "handled_at": "src/cortex/learning/patterns/detector.py:124 (no match in the window, no PatternMatch)"},
       {"kind": "raises", "type": "cannot raise", "handled_at": "the rule passed validate_rule at construction (src/cortex/learning/patterns/detector.py:112)"},
       {"kind": "effect", "type": "clears the process-global PyDatalog session", "handled_at": "src/cortex/validation/logic_engine.py:347"}
     ]},
    {"site": "detector.PatternDetector.scan_and_emit", "callee": "events.EventEmitter.emit",
     "exits": [
       {"kind": "returns", "type": "None", "handled_at": "src/cortex/learning/patterns/detector.py:184"},
       {"kind": "absent", "type": "None", "handled_at": "src/cortex/learning/patterns/detector.py:183 (no bus configured: the match is still returned)"},
       {"kind": "raises", "type": "publish failures", "handled_at": "src/cortex/events/emitter.py:47 (swallowed and logged: the scan never fails on the bus)"},
       {"kind": "effect", "type": "publishes pattern.detected with salience=confidence", "handled_at": "src/cortex/learning/patterns/detector.py:186"}
     ]}
  ]
}
```
