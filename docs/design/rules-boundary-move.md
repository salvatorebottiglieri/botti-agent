# Program Design: rules-boundary-move — the queue's vocabulary moves down, the door stays

> `docs/specs/rules-boundary-move.md` is the contract; this file is the shape.
> Ticket #233 (half of option A for #229). Design written before the code, 2026-12-10.
> The file tree and the new signatures are in the `json design` block at the end.

## Shape of the change

A **move of two definitions plus one deleted import**. No function body changes
behaviour, no table, no route, no wire format, no config key, no exported name:
the dataclass and its enum keep every field and every default, `FeedbackDrain`
keeps its constructor, `AttributionRun` is not touched. The shape is therefore
about **where two definitions live** and **which import edges remain**.

| Definition | Before | After |
|---|---|---|
| `QueuedFeedbackStatus` | `rules/queue.py:39` | `rules/models.py` (after `RuleUse`) |
| `QueuedFeedback` | `rules/queue.py:47` | `rules/models.py` (after the enum) |
| The `if TYPE_CHECKING:` block in `rules/interfaces.py` | names `cortex.rules.queue` | deleted; the names come from `models` at runtime |

Three files change, and two of them only for their imports:

- `src/cortex/rules/models.py` gains the two definitions verbatim — it already
  imports `StrEnum`, `dataclass`, `field`, `datetime`, `UTC` and `UUID`, so the
  move adds **no import** to the vocabulary module.
- `src/cortex/rules/interfaces.py` drops `typing.TYPE_CHECKING` and the block,
  and takes `QueuedFeedback` from `cortex.rules.models` next to `Rule`,
  `RuleState` and `RuleUse`.
- `src/cortex/rules/queue.py` imports both names from `models` and loses the
  imports they needed (`dataclass`, `field`, `StrEnum`); `AttributionRun`,
  `Rule`, `VALIDITY_WINDOW`, `FeedbackQueue` and `RuleService` stay.

## Why `AttributionRun` does not move

Premise P5 in the spec is falsified, and the ADR records the measurement: with
the imports a `models.py`-resident `AttributionRun` would need (`conflicts`,
`feedback`, `service`, `splits`), `system_map.py` collapses `cortex.rules` into
one eleven-node strongly connected component, because `service` already imports
`models`. The class is behaviour with four collaborators, not vocabulary with
none. It stays in `rules/attribution.py`, and `queue.py` keeps importing it for
`FeedbackDrain`'s second parameter. See
[`docs/adr/0030-rules-vocabulary-owns-the-queue-types.md`](../adr/0030-rules-vocabulary-owns-the-queue-types.md).

## Import edges after the move

| From | To | Kind | Before |
|---|---|---|---|
| `rules.interfaces` | `rules.models` | runtime | runtime, plus a type-only `rules.queue` |
| `rules.queue` | `rules.models` | runtime | runtime (`Rule` only) |
| `rules.queue` | `rules.interfaces` | runtime | unchanged |
| `rules.queue` | `rules.attribution` | runtime | unchanged |
| `rules.service` | `rules.interfaces` | runtime | unchanged |

`rules.interfaces` names nothing but `models`; the reported four-node cycle
(`attribution → interfaces → queue → service`) has no closing edge left.

## The boundary contracts: nothing to change

`pyproject.toml` is **not** edited. The two modules that receive and lose the
definitions are the open pair — `interfaces.py` and `models.py` are deliberately
absent from `protected_modules` (ADR-0023 §2) — and `cortex.rules.queue` stays
protected with the same `protected_modules` and the same `allowed_importers`.
The contract that would have to change for this move to pass does not exist,
and no contract is widened: the queue keeps being private even though its
payload is now public.

## Tests: three laws, written red first

`tests/unit/rules/test_boundary.py` is new and pins the spec's three invariants,
each by reading the source with `ast` (the same instrument
`tests/unit/test_module_boundaries.py` already uses for the `shared` kernel):

| Test | Fails when |
|---|---|
| `test_the_vocabulary_imports_no_submodule` | `models.py` gains any `from cortex.rules.<x> import …` |
| `test_the_seam_names_no_implementation_submodule` | `interfaces.py` names `queue` (the #233 defect), `service`, …, **type-only included** |
| `test_the_door_publishes_the_same_names` | `cortex.rules.__all__` differs from `["RuleService", "render_rules", "enqueue_turn"]` |

The first two are red before the move (`interfaces.py:14`,
`from cortex.rules.queue import QueuedFeedback`); the third is green before and
after, and exists so a later edit cannot move the door by accident.

The two test modules that imported the moved names from `queue`
(`tests/unit/rules/fakes.py`, `tests/unit/rules/test_queue.py`) import them from
`cortex.rules.models` — the types' home, not a re-export.

## Witness

`python3 guards/system_map.py --write` regenerates `docs/models/README.md`. The
`cortex.rules` cycle line disappears from the findings and from the diagram;
`rules.interfaces` drops from level 8 to level 1 and `rules.models` stays at
level 0. The `logging` cycle stays and is not this ticket's (#228) — the
regenerated file is committed with `--check` still failing on that half, which
is the honest state, not a suppressed one.

## Decision — the queue payload moves, the run does not

- **Choice**: only `QueuedFeedback` and `QueuedFeedbackStatus` move to
  `cortex/rules/models.py`; `AttributionRun` stays in
  `cortex/rules/attribution.py`; `pyproject.toml` is untouched; the door's
  `__all__` is unchanged.
- **Alternatives rejected**: the spec's original shape, which also moved
  `AttributionRun` (measured: an eleven-node cycle, P5 falsified); putting the
  queue types in `interfaces.py` (inverts the vocabulary/seam order); teaching
  the map or `import-linter` to drop type-only edges (makes this red green and
  hides the next one); an `ignore_imports` entry (I4 forbids exception lists).
- **Consequences**: a smaller diff than the Solution section described and one
  fewer premise holding; the alternative was a bigger cycle behind a green
  guard.
- **Owner sign-off**: 2026-12-10, owner in chat — "A" (option A of #229: fix
  the map first — this ticket plus the resolver fix). The falsified premise is
  reported in the spec's `## Premises` (P5) and in the ADR; the direction
  (break the `cortex.rules` cycle, keep the door) is the owner's and does not
  change.

## External fixtures

None. The feature touches no external system, adds no fixture and reads no
captured sample: every claim is about this repository's own source tree.

## JSON design

```json design
{
 "feature": "rules-boundary-move",
 "file_tree": [
  {
   "kind": "mod",
   "path": "src/cortex/rules/models.py",
   "note": "#233 gains QueuedFeedbackStatus and QueuedFeedback verbatim after RuleUse; no new import — the module already carries dataclass, field, StrEnum, datetime, UTC, UUID"
  },
  {
   "kind": "mod",
   "path": "src/cortex/rules/interfaces.py",
   "note": "#233 deletes the `if TYPE_CHECKING:` block and its typing import; QueuedFeedback comes from cortex.rules.models with Rule, RuleState, RuleUse"
  },
  {
   "kind": "mod",
   "path": "src/cortex/rules/queue.py",
   "note": "#233 loses the two definitions and the dataclass/field/StrEnum imports; imports both names from models; AttributionRun, Rule, VALIDITY_WINDOW, FeedbackQueue, RuleService stay"
  },
  {
   "kind": "mod",
   "path": "tests/unit/rules/fakes.py",
   "note": "#233 InMemoryFeedbackQueue imports QueuedFeedback/QueuedFeedbackStatus from cortex.rules.models, their home"
  },
  {
   "kind": "mod",
   "path": "tests/unit/rules/test_queue.py",
   "note": "#233 the two names move to the existing cortex.rules.models import line; FeedbackDrain/PostgresFeedbackQueue/enqueue_turn stay on queue"
  },
  {
   "kind": "add",
   "path": "tests/unit/rules/test_boundary.py",
   "note": "#233 the three laws: models imports no rules submodule, interfaces names no implementation submodule (type-only included), the door's __all__ is unchanged"
  },
  {
   "kind": "mod",
   "path": "docs/models/README.md",
   "note": "#233 regenerated by guards/system_map.py --write: the cortex.rules cycle is gone, the logging cycle stays (#228)"
  },
  {
   "kind": "mod",
   "path": "docs/specs/rules-boundary-move.md",
   "note": "#233 System Architecture, the invariant table and the falsified premise P5"
  },
  {
   "kind": "add",
   "path": "docs/adr/0030-rules-vocabulary-owns-the-queue-types.md",
   "note": "#233 which module owns the queue payload, why AttributionRun is not vocabulary, why a TYPE_CHECKING edge is still an edge in the map"
  }
 ],
 "signatures": [
  {
   "module": "src/cortex/rules/models.py",
   "language": "python",
   "code": "class QueuedFeedbackStatus(StrEnum):\n    PENDING = \"pending\"\n    ATTRIBUTED = \"attributed\"\n    DROPPED = \"dropped\"\n\n@dataclass(frozen=True)\nclass QueuedFeedback:\n    session_id: UUID\n    rule_ids: tuple[UUID, ...]\n    assistant_turn: str\n    user_reply: str\n    status: QueuedFeedbackStatus = QueuedFeedbackStatus.PENDING\n    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))\n    attributed_at: datetime | None = None\n    id: UUID | None = None"
  },
  {
   "module": "tests/unit/rules/test_boundary.py",
   "language": "python",
   "code": "def test_the_vocabulary_imports_no_submodule() -> None: ...\n\ndef test_the_seam_names_no_implementation_submodule() -> None: ...\n\ndef test_the_door_publishes_the_same_names() -> None: ..."
  }
 ]
}
```
