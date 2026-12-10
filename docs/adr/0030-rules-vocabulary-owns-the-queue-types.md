# ADR-0030: The rules vocabulary owns the queue types, and a type-only edge is still an edge in the map

## Status

Accepted (2026-12-10), owner in chat — "A" (option A of #229: fix the map
first, this record's ticket plus the resolver fix in agentic-workflow#228),
under the 2026-12-09 delegation "ogni agente deve usare il workflow ovviamente".
Implemented by #233. Spec: [`docs/specs/rules-boundary-move.md`](../specs/rules-boundary-move.md)
§ System Architecture. Design: [`docs/design/rules-boundary-move.md`](../design/rules-boundary-move.md).

## Context

ADR-0023 made the rules module a door plus two open modules: `interfaces` (the
two persistence seams) and `models` (the vocabulary). Everything else is
private and enforced by a `protected` contract. What it did not decide is
which of the two open modules owns a type that exists *because* of a seam.

`QueuedFeedback` and `QueuedFeedbackStatus` — the row of a turn waiting for
attribution — were defined in `rules/queue.py`, the implementation that stores
them, and `interfaces.py` named them back through `if TYPE_CHECKING:`. The two
protected contracts stay green on that edge (ADR-0022 §4 drops type-only
imports), and the *map* does not: `guards/system_map.py` draws the static
graph, so it reported

```
cycle src.cortex.rules.attribution -> src.cortex.rules.interfaces
      -> src.cortex.rules.queue -> src.cortex.rules.service
```

a four-node cycle in a module whose runtime graph is a DAG. #229 wants the map
to be a CI gate; a defect that is only an artefact of how the map measures is
still a defect in the artefact, and the gate cannot ship with an exception
list (ADR-0022 §5, invariant I4 — an `ignore_imports` there would be the
exception list the whole contract exists to forbid).

The spec's first shape moved `AttributionRun` into `models.py` too, on the
theory that the queue payload and the run are the same kind of thing. Measured
in a scratch copy of the tree, with the imports such a move needs
(`models.py` importing `conflicts`, `feedback`, `service`, `splits`), the map
collapses `cortex.rules` into a single eleven-node component:

```
cycle src.cortex.rules.attribution -> src.cortex.rules.conflicts
      -> src.cortex.rules.constants -> src.cortex.rules.feedback
      -> src.cortex.rules.interfaces -> src.cortex.rules.models
      -> src.cortex.rules.queue -> src.cortex.rules.render
      -> src.cortex.rules.scoring -> src.cortex.rules.service
      -> src.cortex.rules.splits
```

`service` imports `models`, so a class that takes a `RuleService` cannot live
in `models`. The premise is false, and the record says so rather than moving
the cycle to a bigger one.

## Decision

1. **`models` owns the vocabulary, including the seam's payload.**
   `QueuedFeedback` and `QueuedFeedbackStatus` move to
   `cortex/rules/models.py`. `interfaces.py` imports them from there at
   runtime and names no implementation submodule at all — no `TYPE_CHECKING`
   import survives. The rule is one sentence: a type that another module may
   name, or that an open seam names, lives in the module's vocabulary, not in
   the implementation that happens to use it first.
2. **A `TYPE_CHECKING` edge is not a runtime dependency, and it is still an
   edge in the map.** `exclude_type_checking_imports = true` stays a session
   option (ADR-0022 §4) — an annotation must not be able to fail a boundary
   contract. It does not make `interfaces → queue` a good home for a shared
   type: the map is drawn from the static graph, so the vocabulary layer
   naming the implementation layer is a defect in the shape of the module,
   whatever the runtime does. The fix is to move the type, not to teach the
   map to ignore it.
3. **`AttributionRun` stays in `rules/attribution.py`.** It is behaviour with
   four collaborators, not vocabulary with none. Moving it is not a
   relocation of a definition, it is a new dependency of `models` on `service`,
   `conflicts`, `feedback` and `splits` — a runtime cycle where a static one
   used to be. The queue keeps importing it for `FeedbackDrain`'s constructor;
   that edge points up the package's internal order and closes nothing.
4. **The door does not change.** `cortex.rules` still publishes exactly
   `RuleService`, `render_rules` and `enqueue_turn`, and `interfaces`/`models`
   stay the open pair (ADR-0023). `interfaces.py` and `models.py` are not
   listed in `protected_modules`, so no `pyproject.toml` contract needed
   widening: the move adds vocabulary to a module that is public on purpose,
   and the contract on `cortex.rules.queue` keeps protecting the queue.
5. **The invariants are tests, not prose.**
   `tests/unit/rules/test_boundary.py` pins the three laws — `models` imports
   no rules submodule, `interfaces` names no implementation submodule (type-only
   or not), and the door's `__all__` is unchanged — and the mutation prover
   breaks each one.

## Alternatives rejected

- **Move `AttributionRun` too, as the spec first said.** Measured above: the
  whole package becomes one strongly connected component, and `import
  cortex.rules` would import the service, the LLM-backed classifier and the
  conflict check before `models` finishes loading. A larger cycle is not a
  fix for a smaller one.
- **Put the queue types in `interfaces.py`.** It also breaks the cycle — the
  seam already imports only `models` — but it inverts the order: every reader
  of the payload would import the abstract seam, and `queue` would import
  `interfaces` for a dataclass it fills. `models` is the package's bottom and
  already the home of `RuleUse`, which is the same kind of thing (a row of the
  persistence seam).
- **Teach the map to drop type-only edges, as `import-linter` does.** It
  makes this red turn green with no code change, and it hides the next one:
  the map's job is to show the static graph, and a vocabulary module reaching
  into an implementation is exactly what it should show. It also punishes the
  reader twice — the module stays impossible to read bottom-up.
- **An `ignore_imports` entry for `interfaces → queue`.** The rest of the
  graph is checked with no exception list, by test
  (`tests/unit/test_module_boundaries.py::test_whole_map_contracts_carry_no_exception_list`).
  One exception turns that invariant into a list of exceptions.
- **A `Protocol` for the run in `models`, so `queue` stops importing
  `attribution`.** It removes an edge nothing complains about, adds a public
  name to the vocabulary, and leaves `FeedbackDrain`'s constructor typed by a
  shape only `AttributionRun` implements. Not in this ticket.

## Consequences

- **The map has no `cortex.rules` cycle.** `docs/models/README.md` is
  regenerated and `guards/system_map.py --check` reports one cycle left —
  `logging`, which belongs to agentic-workflow#228 — so #233 is provably not
  the blocker that remains.
- **`interfaces.py` has no `TYPE_CHECKING` block and no upward name.** The
  seam module is now readable with `models` alone, and the next queue-shaped
  type has one obvious home.
- **The vocabulary grows by one row type.** `models.py` is the package's
  bottom and starts carrying a persistence payload; the alternative was a
  second vocabulary module for one dataclass and one `StrEnum`.
- **A reader who looks for `QueuedFeedback` in `queue.py` finds a re-export.**
  The implementation module still imports it, because it fills the rows; the
  definition is one module down.
