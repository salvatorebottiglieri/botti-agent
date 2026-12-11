---
feature: rules-boundary-move
repo: salvatorebottiglieri/botti-agent
branch: feat-233-rules-boundary
tracker: #233
---

# Break the type-only cycle in `cortex.rules`

> Tracker: issue #233. Parent context: #229 (the system map cannot enter CI while this cycle is reported).

## Problem Statement

`guards/system_map.py` reports `src.cortex.rules.attribution -> src.cortex.rules.interfaces -> src.cortex.rules.queue -> src.cortex.rules.service`. The edge back is real statically but **type-only**: `src/cortex/rules/interfaces.py:14` imports `QueuedFeedback` inside `if TYPE_CHECKING:`. The map cannot tell that from a runtime cycle, so the guard stays red and #229 cannot gate the index in CI.

## Solution

Move the two shared types down to the module both sides already import: `QueuedFeedback` (and its status enum) and `AttributionRun` into `cortex/rules/models.py`, the module `interfaces.py` already imports at runtime. The cycle disappears because `interfaces.py` no longer names `queue` or `attribution` at all. `cortex.rules`'s published door keeps exporting the same names.

## User Stories

1. As the maintainer, the rules module has no reported cycle, so the system map can be a CI gate.
2. As a reader, the persistence seam's types live in the vocabulary module, not in the implementation that uses them.

## Premises

Measured on 2026-12-10 against `origin/develop@7ba6614` by the coordinator.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The cycle's back edge is type-only | `sed -n '1,20p' src/cortex/rules/interfaces.py` | `interfaces.py:13-14`: `if TYPE_CHECKING:` then `from cortex.rules.queue import QueuedFeedback` | Confirmed |
| P2 | `rules/models.py` is already the vocabulary module imported at runtime by `interfaces.py` | `grep -n "from cortex.rules.models" src/cortex/rules/interfaces.py` | `interfaces.py:11`: `from cortex.rules.models import Rule, RuleState, RuleUse` | Confirmed |
| P3 | The two types are defined in the implementation modules, not in `models.py` | `grep -n "class QueuedFeedback\|class AttributionRun" src/cortex/rules/*.py` | `attribution.py:35` `AttributionRun`; `queue.py:48` `QueuedFeedback` (and `:39` `QueuedFeedbackStatus`) | Confirmed |
| P4 | The module boundary is enforced mechanically, so a move must update it | `grep -n "rules internals are private" -A8 pyproject.toml` | contract with `protected_modules` including `cortex.rules.service` and the `cortex.rules` layer entry | Confirmed |
| P5 | `AttributionRun` can move to `models.py` with the queue types | the move's import set applied in a scratch copy (`models.py` + `from cortex.rules.{conflicts,feedback,service,splits} import ...`), then `guards/system_map.py --root <copy> --write` | eleven-node cycle: `rules.attribution → rules.conflicts → rules.constants → rules.feedback → rules.interfaces → rules.models → rules.queue → rules.render → rules.scoring → rules.service → rules.splits` | Falsified — `AttributionRun` is a service collaborator, not vocabulary; only `QueuedFeedback`/`QueuedFeedbackStatus` move (ADR-0030) |

## System Architecture

Classification: modular-monolith boundary work inside one delivered module. No
endpoint, no stored data, no new runtime flow: the artifacts are the rules
module's internal import graph and the map that reports it. `cortex.rules`'s
public surface — the door and the two open vocabulary modules — does not
change; only where inside the module a queue type lives.

The move is smaller than the Solution section asked for, because premise P5 is
false. `AttributionRun` takes a `RuleService`, a `ConflictCheck`, a
`FeedbackClassifier` and a `SplitProposer`, and `service` already imports
`models`: putting the class in `models.py` does not remove an edge, it makes
`models` and `service` import each other at runtime and collapses the whole
package into one eleven-node cycle. The cycle #233 reports has exactly one
cause — the queue payload — and that is what moves.

### Module map — `cortex.rules` after the move

| Submodule | Role | May import, inside `cortex.rules` | Read by |
|---|---|---|---|
| `models` | **the vocabulary**: `Rule`, `RuleSpec`, `RuleUse`, `RuleState`, `RuleOrigin`, `UseOutcome`, the two errors, and now `QueuedFeedback`, `QueuedFeedbackStatus` | nothing | every submodule, other modules |
| `interfaces` | **the seams**: `RuleRepository`, `FeedbackQueue` | `models` | `service`, `queue`, `repository` |
| `constants` | the numbers; annotation-only `models` import | `models` | `queue`, `service`, `scoring` |
| `service`, `queue`, `attribution`, `conflicts`, `feedback`, `render`, `repository`, `scoring`, `splits` | implementation: behaviour and storage | vocabulary, seams, each other acyclically | the door, `cortex.main`/`cortex.cli` |
| `__init__` — the door | `RuleService`, `render_rules`, `enqueue_turn` (unchanged) | `service`, `queue`, `render` | every other module |

The two open modules stay open (ADR-0023 §2): `models` is the module's
bottom, `interfaces` sits directly above it and names nothing else. The map's
levels confirm it after the move: `rules.models` at 0, `rules.interfaces` at 1,
and no strongly connected component in `rules`.

### System invariants

| Invariant (law) | Negation → test | Verified in |
|---|---|---|
| It must always be true that `cortex.rules.models` imports no other `cortex.rules` submodule — the vocabulary is the bottom of the package | `models.py` gains any `from cortex.rules.<x> import …` | `tests/unit/rules/test_boundary.py::test_the_vocabulary_imports_no_submodule` |
| It must always be true that `cortex.rules.interfaces` names no implementation submodule, type-only or not | `interfaces.py` names `queue` (the #233 defect), `service`, or any implementation, even inside `if TYPE_CHECKING:` | `tests/unit/rules/test_boundary.py::test_the_seam_names_no_implementation_submodule` |
| It must always be true that the rules door publishes exactly `RuleService`, `render_rules`, `enqueue_turn` | a name added to, or dropped from, `cortex.rules.__all__` | `tests/unit/rules/test_boundary.py::test_the_door_publishes_the_same_names` |

The queue's data laws (one row per turn, a blank reply never enqueued, pending
rows not dropped inside the validity window) are unchanged by a type move and
still pinned where `docs/specs/rule-system.md` says: `tests/unit/rules/test_queue.py`.

### Architecture notes

- **A `TYPE_CHECKING` edge is not a runtime dependency, but it is still an
  edge in the map's model.** The map is drawn from the static import graph, so
  the only way to make it say "no cycle" is to stop naming the implementation
  from the vocabulary layer. `exclude_type_checking_imports = true`
  (ADR-0022 §4) exists so an annotation cannot *fail a contract*; it does not
  make the edge a good place for a shared type.
- **No `pyproject.toml` contract changes.** `interfaces` and `models` are the
  open pair (ADR-0023 §2), so the contract that protects `cortex.rules.queue`
  still protects the queue, and the score/repository contracts are untouched.
  Widening any of them to admit the new spelling would be the opposite of this
  ticket.
- **The move is visible in one generated document.** `docs/models/README.md`
  is regenerated by `guards/system_map.py --write`; the `cortex.rules` cycle
  line disappears, and the `logging` cycle stays because it belongs to
  agentic-workflow#228, not here.
- Decision: [`docs/adr/0030-rules-vocabulary-owns-the-queue-types.md`](../adr/0030-rules-vocabulary-owns-the-queue-types.md).

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the issue is the design; the spec transcribes it and falsifies its premises |
| 2 · Product review | skip | no UI |
| 3 · System architecture | run | a move inside a delivered subsystem changes which module owns a contract; the ADR records why and what the door guarantees |
| 4 · Tickets | skip | one move plus its regenerated map and model doc |
| 5 · Program design | run | new module contents and the re-export surface need a file-tree and signature contract before the move |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente"; and 2026-12-10, owner in chat — "A" (option A: fix the map first, this ticket plus the resolver fix).

Model skipped — no flow, no interaction, no state: a module move behind an unchanged door.

## Tickets

- #233 — move `QueuedFeedback`/`QueuedFeedbackStatus` and `AttributionRun` into `cortex/rules/models.py`, keep the door, update the boundary contracts, regenerate `docs/models/README.md`, and prove `system_map.py --check` no longer reports `cortex.rules`. Blocked by: the resolver fix in `agentic-workflow#228` (the other cycle must also be gone before `--check` exits 0, but this half is measurable on its own).

## Delivery

One PR against `develop`, not merged by the implementing agent. The
`AttributionRun` half of the original Solution is the falsified premise P5 and
stays out of scope; the door and every contract are unchanged.

- #233 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/234 · Model: n/a — no flow, no interaction, no state (the spec's `Model skipped` line stands; the moved types keep every field, default and enum member, so no statechart changes) · Mutation: rules-boundary-move-mutation-r2
