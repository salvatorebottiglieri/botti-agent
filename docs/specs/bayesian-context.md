---
feature: bayesian-context
repo: salvatorebottiglieri/botti-agent
branch: feat-121-bayesian-context
tracker: #121
---

# Bayesian network for latent-context inference

> Tracker: issue #121. The issue carries the design; this file transcribes it into the workflow's spec, and the premises below were falsified against the code before the phases ran — two of them died and the design changed with them.

## Problem Statement

Cortex knows what happened (a reservoir says "something happened", facts carry a location and an activity) but not what the user is probably doing. The memory context bundle and the recommendation path have no calibrated estimate of latent state, so the LLM is asked to synthesize it from raw evidence.

## Solution

A small discrete Bayesian network over the evidence: posterior over `working`, `commuting`, `resting`, `socialising`, `sleeping`, consumed by the memory context bundle. Structure hand-crafted in v1, ≤ 10 nodes, variable elimination, CPTs updated online with a prior fallback until enough samples.

## User Stories

1. As the LLM, the context bundle tells me the posterior over the user's state instead of raw evidence only.
2. As the user, an inferred state is a fact I can inspect, with its confidence.
3. As the maintainer, the network does not lie confidently on sparse data: priors until a threshold.

## Premises

Measured on 2026-12-09 against `origin/develop@7ae1230` by the coordinator, reading and grepping the named files. Verdicts marked **Refuted** changed the design.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | Pure NumPy or `pgmpy`; the choice is made at ADR time | `grep -n numpy pyproject.toml` and `grep -c pgmpy pyproject.toml` | `numpy>=2.5.2` is a dependency; `pgmpy` is absent | Confirmed |
| P2 | The posterior is persisted as a `FactType.CONTEXT` fact | `sed -n '11,40p' src/cortex/memory/models.py` | the enum has `USER_PREFERENCE`, `USER_FACT`, `LOCATION`, `TIME`, `ACTIVITY`, `PAYMENT`, `CALL_LOG`, `APP_USAGE`, `CALENDAR`, `WEATHER`, `DEVICE_STATUS`, `ENTITY`, `RELATIONSHIP`, `CONCEPT`, `CUSTOM` — **no `CONTEXT`** | Falsified — either the enum gains `CONTEXT` (a documented contract change) or the posterior rides another type; the ADR decides |
| P3 | `ContextProvider.get_memory_context()` is the consumer | `grep -n "def get_memory_context" src/cortex/memory/context_provider.py` | `context_provider.py:51` | Confirmed |
| P4 | The "Recommender" consumes the posterior | `grep -rn "class Recommender" src/cortex` | no class; only a `recommendation.executed` event branch in `src/cortex/execution/module.py:385` | Falsified — there is no Recommender component to wire; the consumer is the context bundle only and the issue's scope narrows |
| P5 | One new migration is enough | `ls migrations` | last is `011_queued_feedback.sql` | Confirmed — the CPT table is `012_*.sql` |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the published issue #121 is the design; the premises above are falsified and two of them changed it |
| 2 · Product review | skip | no UI |
| 3 · System architecture | run | a new inference module, a stored CPT table (migration 012), the `FactType` contract decision and the wiring in the composition root |
| 4 · Tickets | run | the issue spans schema → inference core → CPT update → context bundle; split into tracer bullets |
| 5 · Program design | run | new signatures, a data model, a numeric kernel |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

## Model

```mermaid
flowchart LR
    A[facts: location, activity, calendar] --> B[evidence → node states]
    T[clock: part of day, day type] --> B
    D[(bn_cpts: node, parent_state, counts)] --> B
    B --> C{Bayes net: variable elimination}
    D -->|sum counts < N| E[prior fallback]
    E --> C
    C --> F[posterior: P(state)]
    F --> G[context bundle: MemoryContext.context]
    F --> H[context.inferred event]
    A --> I[CPT update: Dirichlet counts]
    I --> D
```

### Sequence

```mermaid
sequenceDiagram
    participant Builder as ContextBuilder
    participant Provider as ContextProvider
    participant Service as ContextInferenceService
    participant Repo as FactRepository
    participant CPT as bn_cpts
    participant Net as DiscreteBayesNet
    participant Store as FactStore
    participant Bus as EventEmitter

    Builder->>Provider: get_memory_context(session, query)
    Provider->>Service: infer(now)
    Service->>Repo: get_by_type(LOCATION | ACTIVITY | CALENDAR)
    Repo-->>Service: the latest location and activity, and up to ten calendar facts
    Service->>Service: build EvidenceBundle from facts + clock
    Service->>CPT: rows for the learnable nodes (location, activity)
    CPT-->>Service: counts, or no row
    Service->>Net: posterior with cells = learned when samples_seen >= N, else prior
    Net-->>Service: P(user_state)
    Service->>CPT: increment the observed cells (online Dirichlet update)
    Service->>Store: store_inferred(Fact(CONTEXT, confidence=max(distribution)))
    Store->>Repo: update the active context.inferred row in place
    Service->>Bus: emit context.inferred (salience 0.3)
    Service-->>Provider: ContextPosterior
    Provider-->>Builder: MemoryContext(context=posterior, degraded_dimensions=[])
    Note over Provider,Builder: a failure here degrades the context dimension only
```

### Lifecycle inventory

| Entity | States | Triggered by |
|---|---|---|
| CPT row | prior-only → learning → learned | `samples_seen` crossing the threshold |

## System Architecture

Module: `cortex.memory.inference` — a sub-package of `cortex.memory`, not a new top-level module. It adds one stored table (`bn_cpts`, migration 012), one published name on the memory door (`render_context`; `ContextInferenceService` and `ContextPosterior` are reached from the sub-package by the composition root and by Memory's own `ContextProvider`), one field on the shared bundle and one event. The decision to put it inside Memory rather than Learning (the research doc's tentative `learning/bayes/`) is in ADR-0026: `learning` already imports `memory` (`learning/patterns/projection.py`), so a `memory → learning` edge would be a sibling cycle that `lint-imports` refuses, and the posterior *is* derived memory knowledge.

### Module map

| Module | Bounded context (`CONTEXT.md`) | Published interface | Owns (stored data) | Depends on | Publishes events |
|---|---|---|---|---|---|
| memory | Memory — latent context inference | `render_context` (from `cortex.memory`); `ContextInferenceService.infer` and `ContextPosterior` (from `cortex.memory.inference`, for the composition root and Memory itself) | `bn_cpts`; the `context.inferred` Fact | db, events (`EventEmitter`), shared (bundle types) | `context.inferred` — new |
| shared | — | `MemoryContext.context` — a new field | — | nothing at runtime (ADR-0022) | — |
| agentic | Agentic loop | — | — | memory (renders the posterior into the prompt) | — |
| main / cli | composition root | — | — | memory (constructs the service) | — |

```mermaid
flowchart LR
  main --> memory
  agentic --> memory
  memory --> db
  memory --> events
  memory -. context.inferred .-> events
```

One edge is new and it goes out of Memory: `memory -. context.inferred .-> events`. Memory already imports `cortex.events` (`memory/interfaces.py` imports `events.base`), so the emitter adds a call, not an edge. No new top-level module, therefore no change to the `layers` order in `pyproject.toml`; the package is added to the existing *memory internals are private to memory* contract.

### Data model

Migration 012, additive only: one new table, created with guards so a re-run is safe.

```sql
-- 012_bn_cpts.sql
-- The learnable cells of the latent-context Bayesian network (#121, ADR-0026).
-- One row per (node, parent_state); `counts` holds the Dirichlet parameters —
-- the sufficient statistic of the online update — and the CPT distribution is
-- counts / sum(counts), computed at read time. `samples_seen` is that sum: it is
-- derived, never stored, so it cannot drift from the counts.
CREATE TABLE IF NOT EXISTS bn_cpts (
    node VARCHAR(40) NOT NULL,
    -- the parents' labels joined by '|' in the structure's parent order
    -- ('day|weekday'); '' for a node with no parent.
    parent_state TEXT NOT NULL,
    counts JSONB NOT NULL CHECK (jsonb_typeof(counts) = 'object'),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (node, parent_state)
);
```

Two deliberate deviations from the issue's sketch (`distribution_jsonb, samples_seen`), both in ADR-0026: the column holds **counts**, because a stored normalisation cannot be updated online without losing the number of observations it came from, and `samples_seen` is **derived** as `sum(counts)` rather than stored, because a derived duplicate is one more thing that can drift from the truth beside it. Only `location` and `activity` have rows here; the diagnostic layer's cells are hand-written and never learned (invariant 3), so `user_state` never appears in this table.

`facts.type` is a `VARCHAR(50)` with no `CHECK` constraint (`003_facts.sql`), so `FactType.CONTEXT = "context"` needs no data migration: the enum gains one member and the schema is already able to store it. That additive member is the contract change — the one P2 forced — and it is written down in ADR-0026 and `CONTEXT.md`.

### System invariants

The campaign format: law → the negation, which becomes the test's query/predicate → where the test lives. Each row's test is written in phase 6 **before** its implementation, and every row is executed by the mutation prover, not read off the diff.

| Invariant (law) | Negation → test | Verified in |
|---|---|---|
| It must always be true that the posterior is a distribution over every latent state: one non-negative entry per state, summing to 1, and equal to a brute-force enumeration of the joint | a posterior whose entries do not sum to 1 (±1e-9), a missing state, or a variable-elimination answer that differs from the enumerated joint | `tests/memory/inference/test_network.py` (VE ≡ brute force over a rich set of evidence combinations), `tests/memory/inference/test_structure.py` |
| It must always be true that a cell below the sample threshold contributes **exactly** its prior — the same posterior as if the `bn_cpts` row did not exist — and that a world with no observation at all yields the latent prior, never a uniform guess | a cell with `samples_seen < SAMPLE_THRESHOLD` that moves the posterior by any amount, or a no-evidence posterior that differs from `structure.LATENT_PRIOR` | `tests/memory/inference/test_fallback.py` (exact equality on a cell with 19 samples, and 20 samples moving it), `tests/memory/inference/test_service.py` |
| It must always be true that no learned cell has a latent parent: `bn_cpts` never names `user_state`, because the diagnostic direction is the designer's claim and no observation can label it | a `bn_cpts` row for `user_state`, or a write for any node outside `structure.LEARNABLE_NODES` | `tests/memory/inference/test_store.py` (a write to a non-learnable node is refused, over all nodes of the structure), `tests/memory/inference/test_structure.py` |
| It must always be true that the posterior is one Fact whose `confidence` is the maximum of its `payload.distribution`, and that no second active `context.inferred` fact exists | two active `context.inferred` facts, or a `confidence` that is not `max(distribution)` | `tests/memory/inference/test_service.py` (two inferences leave one row, the second updated in place), `tests/memory/test_fact_store.py` |
| It must always be true that `store_inferred` writes only a `CONTEXT` fact, so the evidence engine stays the only writer of every other fact's confidence | a `LOCATION` (or any non-`CONTEXT`) fact whose confidence `store_inferred` wrote | `tests/memory/test_fact_store.py` |
| It must always be true that inference never fails a reasoning step: a failing CPT store or kernel degrades the `context` dimension and leaves the other four dimensions intact | `get_memory_context` raising, or returning `context=None` with no `"context"` in `degraded_dimensions` | `tests/memory/test_context_provider.py` |
| It must always be true that the evidence bundle is a pure function of the active facts and the clock: same facts and same instant → same bundle, in the same order | two bundles from the same facts and instant that differ, or a bundle that depends on insertion order | `tests/memory/inference/test_evidence.py` |
| It must always be true that `bn_cpts` is written only by `cortex.memory.inference` | an import of `cortex.memory.inference.store` outside `cortex.memory`, `cortex.main` and `cortex.cli` (every write goes through it) | `pyproject.toml` contract *memory internals are private to memory* (`cortex.memory.inference` added to it), run by `uv run lint-imports` in CI |
| It must always be true that the hand-crafted structure is closed and separates the labelled periods: every node has one prior cell per parent-state tuple and every cell covers every child state, a night-at-home-idle period ranks `sleeping` first, and a weekday calendar-meeting period ranks `working` first | a structure with a missing cell (whose lookup would fall back silently to a default), or either labelled period's argmax coming out different | `tests/memory/inference/test_structure.py` (closure over every node), `tests/memory/inference/test_labelled_periods.py` (the two periods, end to end through the service) |

### Architecture notes

- **Which way the edges point, and why that is the learning story.** `location ← part_of_day, day_type` and `activity ← location, part_of_day` are the **learnable** cells: every variable in the cell is observed, so counting them needs no label and cannot feed on the model's own beliefs. `user_state ← location, part_of_day, calendar` is the **hand-written** diagnostic layer: nothing in the system can label the latent state in v1, so a learned diagnostic CPT would be the model learning from its own posterior — a collapse dressed as learning. This is invariant 3, and it is why `bn_cpts` never names `user_state`.
- **The learned cells still move the posterior.** An unobserved evidence node is marginalised, not defaulted: when no `ACTIVITY` fact exists, `P(activity | location, part_of_day)` is the learned cell and it weights the mixture that produces `P(user_state)`. When the activity *is* observed, the cell cancels in the normalisation — which is correct, and is why the network is generative in the evidence layer and diagnostic only at the latent node.
- **Absence of evidence is marginalisation, not a third value.** There is no `unknown` state on any node: an unobserved node is summed out by variable elimination. A third value would need its own CPT and would claim to be an observation of the absence, which is a different and much stronger statement than "nobody told us".
- **The confidence writer.** `FactStore.add_fact` hands every fact's confidence to the evidence engine (ADR-0013). That is right for a fact that records a proposition about the world and wrong for a posterior, whose confidence *is* the model's number: routing it through `update_rule` would map `P=0.9` to `0.71` and destroy the calibration the feature exists to provide. `FactStore.store_inferred` is the narrow seam that owns this exception, and it refuses every type but `CONTEXT` so the exception cannot spread (invariant 5).
- **Where the online update happens.** `ContextInferenceService.infer()` observes the current evidence and, for each observed learnable node, increments that cell's counts. No scheduler and no bus subscription are added: `get_memory_context()` already runs once per reasoning step, so the CPTs learn at conversation rate. Consequence, stated rather than hidden: the counts are turn-weighted, not dwell-weighted — a place visited once but stayed at all day counts once per turn.
- **Cost.** Six nodes, a 480-cell joint, three `SELECT`s (one row for `location`, one for `activity`, up to ten for `calendar`), sub-millisecond variable elimination, one upsert and one event per reasoning step. No LLM call and no reservoir retraining.
- **Fail-open by construction.** The dimension is wrapped like the other four: a dead table or a corrupt cell degrades `context` and the turn proceeds without a posterior. A wrong-but-fresh posterior is worse than none.

## Tickets

Published as sub-issues of #121, in dependency order. Work the frontier: a ticket can start as soon as its blockers are done. The parent issue carries the summary comment (`https://github.com/salvatorebottiglieri/botti-agent/issues/121#issuecomment-7565690751`).

- #206 — the inference kernel and the hand-crafted structure (`models`, `structure`, `network`, `constants`; VE ≡ brute force, closed structure). Blocked by: none.
- #207 — the CPT table `012_bn_cpts.sql` and the prior fallback (`store`, `resolve_cells`). Blocked by: #206.
- #208 — facts and the clock become an evidence bundle (`evidence`; the pure mapping). Blocked by: #206.
- #209 — the inferring service and two labelled periods (`service`; the online update). Blocked by: #207, #208.
- #210 — the posterior is a Fact, an event and a bundle field (`FactType.CONTEXT`, `store_inferred`, `context.inferred`, `MemoryContext.context`, the wiring). Blocked by: #209.

## Delivery

- #206 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/211 · Model: docs/models/bayesian-context.md · Mutation: bayesian-context-mutation
- #207 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/211 · Model: docs/models/bayesian-context.md · Mutation: bayesian-context-mutation
- #208 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/211 · Model: docs/models/bayesian-context.md · Mutation: bayesian-context-mutation
- #209 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/211 · Model: docs/models/bayesian-context.md · Mutation: bayesian-context-mutation
- #210 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/211 · Model: docs/models/bayesian-context.md · Mutation: bayesian-context-mutation
