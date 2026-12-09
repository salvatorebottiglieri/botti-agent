# Datalog pattern detectors: a rule catalogue in `learning`, on the validator's engine

## Status

Accepted (2026-12-09). Implemented by #122. Spec: `docs/specs/datalog-detectors.md`.
Vocabulary: `CONTEXT.md` (`## Patterns`).

## Context

Cortex can say *how likely* something is — the reservoir readouts produce
scores — and it can say *whether a derivation is consistent* — the `LogicEngine`
rejects a concept proof (ADR-0007). It cannot say **which pattern it found and
which facts prove it**. "pattern score = 0.87" is not something a user can
confirm or correct; `commute_route(user, home, work)` with the three facts that
support it is.

The issue asks for a rule catalogue over the fact store, evaluated by the
PyDatalog engine that already exists, emitting `pattern.detected` with the
supporting fact ids. Three things had to be decided before writing it: where the
code lives, what a rule is, and how the engine is reached without a second
PyDatalog wrapper.

**Where it lives.** `src/cortex/rules/` is taken by the learned-rule system
(ADR-0020): prescriptions the user dictates or Cortex proposes, scored by the
outcomes of their uses. A pattern detector is not that. It has no lifecycle, no
score over uses, no user approval — it is a query that fires or does not, and
each firing cites facts. Two different concepts under one module name is exactly
the collision CONTEXT.md's vocabulary exists to prevent.

The issue's design section puts the detectors in the Learning Module, which is
also the module that owns `pattern.detected` in the event vocabulary. That is
where they went: `src/cortex/learning/patterns/`, with its data files under
`patterns/rules/` — the issue's illustrative `learning/rules/` would have put a
second thing called "rules" in the tree. A sub-package of an existing group-6
module. It costs no change to the enforced order in `pyproject.toml`
(ADR-0022) and no new `protected` contract (ADR-0023), and it keeps "who emits
`pattern.detected`" answerable by reading the module map. A new top-level
`cortex.patterns` module was rejected: a new module is placement plus a
contract plus a row in the map, for a subsystem whose only producer and only
consumer are in `learning`.

**What a rule is.** A `.dl` file with a small `# key: value` header (`name`,
`description`, `window_days`, `output`) and one Datalog clause. The clause must
be in the **strict subset the `LogicEngine` already enforces** — atoms, variables,
quoted constants, `<=`, `&` — because that parser is the one that exists to stop
`pyDatalog` from compiling a string as Python. A `# window_days` header is
mandatory and is applied by the loop, before projection: a rule cannot widen its
own horizon. Every body predicate must be one a projector emits, or the rule is
refused at load — a rule that could never fire is the silent failure the
catalogue exists to prevent.

That subset has no aggregation and no comparisons, which is why "at least three
times, same merchant, similar amount" cannot be written directly. The missing
power goes in the **projection** (`learning/patterns/projection.py`), one
projector per fact type, where Python does what Datalog cannot:

- **order** — per group, in `created_at` order, each fact gets an `occurrence`
  index, so "three times" is three conjuncts on indices `1`, `2`, `3`;
- **bands** — an amount is quantised to 0.1, so `12.99` and `13.00` unify.

Every atom carries the **fact id last**, so the answer itself is the provenance:
the detector maps each id back to its `Fact` and never reconstructs it.

**How the engine is reached.** The `LogicEngine` gained one general seam,
`evaluate_rule(facts, rule)` (plus `ground_atom` to serialise a projected fact
and `rule_shape` for the catalogue's checks: head arity, and the body predicates
some projector must emit). It is the same engine,
the same grammar, the same process-global lock and the same cleared session per
call — `load_facts`/`validate_derivation` are untouched, and the concept
validation path does not change behaviour. A second PyDatalog wrapper in
`learning` was rejected: it would be two parsers to keep safe and two notions of
"a valid clause".

## Decision

1. **The detectors are `cortex.learning.patterns`.** Rules are data files in
   `learning/patterns/rules/*.dl`; the loop (`detector.py`), the catalogue
   loader (`catalogue.py`) and the projection (`projection.py`) are code.
   `cortex.rules` stays the learned-rule system, unchanged.
2. **One `.dl` file is one rule.** The name comes from the file name (header and
   file must agree), the window and the output names come from the header, and
   the clause is the rest of the file. The clause is validated against the
   engine's grammar, its body predicates against the projectors, and its head
   layout against `output`. A malformed file raises `RuleCatalogueError` at
   load: a rule that silently never fires looks exactly like a pattern
   that was never there.
3. **The head layout is `output names…, fact ids…`.** `output` names the head's
   leading arguments (the pattern's values); the rest are supporting fact ids.
   The catalogue checks the layout against the head's arity at load, so a rule
   that cites no fact is refused before it runs.
4. **The rule window is enforced by the loop, per rule.** `scan` filters the
   facts to `created_at >= now - window_days` before projecting, and a fact id
   that is not in the window makes the answer unexplainable and is discarded.
5. **The payload is the explanation.** `pattern.detected` carries `rule`,
   `description`, `values`, `confidence`, `window_days`, `fact_ids`, `facts`
   (id, type, natural-language form, confidence), the `derivation` (the clause
   that fired) and `detected_at`. Confidence is the **minimum** of the cited
   facts' confidences — a conjunctive derivation is as strong as its weakest
   link — and it is the event's salience.
6. **One announcement per pattern, while it lasts.** `scan_and_emit` replaces its
   in-memory signature set with what the scan found and publishes what is new,
   so an hourly scan of an unchanged fact base is silent, a pattern that comes
   back is news again, and a restart re-announces once.
7. **The composition root starts an hourly scan.** `main.initialize_app` builds
   the detector with `builtin_catalogue()`, one `LogicEngine` and an emitter on
   the bus, and a background task scans the most recent active facts. Patterns
   are read out of the fact base, not per event: a subscription is not news one
   payment earlier.

## Alternatives rejected

- **Put the detectors in `cortex.rules`.** The learned-rule system is scored,
  staged, user-approved state with tables and a lifecycle; a detector is a
  stateless query. Sharing a module would make `CONTEXT.md`'s "Rule" mean two
  things, and the `protected` contract would have to admit a second concern's
  files.
- **A new top-level `cortex.patterns` module.** It is honest about being a
  separate concern and costs a layer entry, a `protected` contract, a row in the
  module map and an acyclic-sibling edge — for a package that `learning` would
  still be the only importer of, and whose event `learning` already owns.
- **Write the catalogue in full Prolog and hand it to `pyParser`.** It is what
  the research note sketches (`count(...) >= 10`, `abs_days(...)`), and it turns
  a data file into executable Python: the same reason ADR-0007 built a strict
  parser for LLM output applies to a file a future "teach Cortex" feature would
  let a user edit.
- **Fork the `LogicEngine` into `learning`.** Two PyDatalog sessions, two
  parsers, two sets of sanitisation rules — and the second one would be written
  by whoever needs the next pattern, without the first one's tests.
- **Emit the answer without the fact ids in the head.** Provenance would then be
  reconstructed in Python from the projected values, which is a second matching
  implementation beside the Datalog one, and it breaks the moment two facts
  share a value.
- **Evaluate every rule on every fact insert.** The fact store writes on every
  sensory event; a full catalogue evaluation per write is the cost the research
  note already warns about. The scan is hourly and bounded by count.
- **Emit a `Fact` (or a `Concept`) per pattern instead of an event.** The fact
  store is the input of detection; writing detections back into it would make
  the next scan read its own output, and there is no consumer for a
  pattern-fact today. `pattern.detected` is the event the vocabulary already
  has.

## Consequences

- **Adding a pattern over a projected fact type is one file.** Drop a `.dl` in
  `learning/patterns/rules/` — no loop, engine, wiring or test change. The test
  suite proves it by loading a catalogue from a temp directory and detecting a
  pattern that does not exist in `src/`.
- **A new fact type is a projector, not a rule.** The projection is the only
  place a rule cannot reach: `payment` and `location` atoms exist because
  `projection.py` projects them. A rule over `activity` needs a projector for
  it — the deliberate cost of keeping aggregations out of the rule language.
- **The grammar is the limit, and it is a feature.** No comparisons, no
  arithmetic, no negation. A pattern that needs them needs a projector change,
  which is code review, tests and a spec update — visible, unlike a rule that
  quietly executes.
- **The catalogue is bounded by the scan, and the scan by its horizon.** The loop
  reads the most recent 500 active facts *of each projected fact type*, so no
  type can crowd another out and a rule whose window is longer than that horizon
  still sees fewer facts than it asked for. Both numbers are constants in
  `main.py`, not promises.
- **A detector failure costs an hour.** The scan loop catches, logs and waits
  for the next interval, exactly like the evidence sweep and the feedback drain;
  a pattern is not urgent.
- **An in-memory announcement set is a restart behaviour.** After a restart the
  current patterns are announced once more; nothing is persisted, because a
  pattern is derived state and the facts are the truth. The set holds one scan's
  worth of signatures, so it cannot grow with uptime.
- **`LogicEngine` now has three public entry points.** `load_facts` /
  `validate_derivation` are the ADR-0007 path; `evaluate_rule` / `ground_atom` /
  `rule_shape` are the general session, re-exported by `cortex.validation`'s door
  (ADR-0023). Both paths are checked by the same parser, and the engine still
  holds one program at a time.
- **`learning` publishes the pattern names but stays outside the five protected
  modules.** `PatternDetector`, `PatternMatch`, `PatternRule`, `builtin_catalogue`
  and `PROJECTED_FACT_TYPES` leave through `cortex.learning.__init__`, but
  ADR-0023's contract list is unchanged: this door is a surface, not yet a check.
  Giving `learning` a `protected` contract is a ticket of its own, and it would
  cover the reservoir's internals too.
