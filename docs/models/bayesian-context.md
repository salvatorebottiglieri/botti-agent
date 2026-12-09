---
feature: bayesian-context
area: memory
entities: [ContextPosterior, CPT cell]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/121
---

# Model: bayesian-context

The latent-context Bayesian network as built through #206–#210: the evidence
facts and the clock become a posterior over `working / commuting / resting /
socialising / sleeping`, the network learns the generative cells online, and the
answer is one Fact, one event, one bundle field and one prompt line. Spec:
`docs/specs/bayesian-context.md`; design: `docs/design/bayesian-context.md`;
decision: ADR-0026.

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `CPT cell` | yes — `samples_seen` crossing `SAMPLE_THRESHOLD` (prior-only → learning → learned) | required, see [CPT cell](#cpt-cell) |
| `ContextPosterior` | no — it is replaced wholesale on every reasoning step and nobody transitions between two of them | — |
| `ContextState` | no — a closed dimension of five values, not a lifecycle | — |
| The `context.inferred` Fact | no — one active row, rewritten in place each step; never a history | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| Network | module | src.cortex.memory.inference.network | `src/cortex/memory/inference/network.py` |
| Structure | module | src.cortex.memory.inference.structure | `src/cortex/memory/inference/structure.py` |
| Store | module | src.cortex.memory.inference.store | `src/cortex/memory/inference/store.py` |
| Evidence | symbol | src.cortex.memory.inference.evidence.build_evidence | `src/cortex/memory/inference/evidence.py` |
| Fallback | symbol | src.cortex.memory.inference.network.resolve_cells | `src/cortex/memory/inference/network.py:26` |
| Service | symbol | src.cortex.memory.inference.service.ContextInferenceService.infer | `src/cortex/memory/inference/service.py` |
| Posterior | entity | src.cortex.memory.inference.models.ContextPosterior | `src/cortex/memory/inference/models.py` |
| CPT cell | entity | src.cortex.memory.inference.models.CPTRow | `src/cortex/memory/inference/models.py` |
| FactWriter | symbol | src.cortex.memory.fact_store.FactStore.store_inferred | `src/cortex/memory/fact_store.py` |
| Provider | symbol | src.cortex.memory.context_provider.ContextProvider.get_inferred_context | `src/cortex/memory/context_provider.py` |
| Bundle | entity | src.cortex.shared.bundle.MemoryContext | `src/cortex/shared/bundle.py` |
| Line | symbol | src.cortex.memory.inference.render.render_context | `src/cortex/memory/inference/render.py` |
| Prompt | symbol | src.cortex.agentic.reasoner.Reasoner._build_prompt | `src/cortex/agentic/reasoner.py` |
| Event | entity | src.cortex.events.types.EventTypes | `src/cortex/events/types.py` |
| Table | external | migrations/012_bn_cpts.sql | `migrations/012_bn_cpts.sql` |

## Flow

```mermaid
flowchart LR
  Facts[(LOCATION / ACTIVITY / CALENDAR facts)] --> Evidence[Evidence]
  Clock[Clock] --> Evidence
  Evidence -->|observed node states| Service[Service.infer]
  Table[(bn_cpts)] --> Store[Store.load]
  Structure[Structure: hand-written priors] --> Fallback[Fallback.resolve_cells]
  Store --> Fallback
  Fallback -->|one cell per node and parent state| Network[Network: variable elimination]
  Evidence --> Network
  Network --> Posterior[Posterior: P_context_state]
  Service --> Network
  Service -->|one increment per observed learnable node| Store
  Service --> CPT["CPT cell"]
  Service --> FactWriter[FactWriter.store_inferred]
  FactWriter -->|one FactType.CONTEXT row, confidence = max| Posterior
  Service --> Event[Event: context.inferred, salience 0.3]
  Provider[Provider.get_inferred_context] --> Service
  Service --> Provider
  Provider --> Bundle[Bundle: MemoryContext.context]
  Bundle --> Line[Line: render_context]
  Line --> Prompt[Prompt: one system message]
```

### Sequence

```mermaid
sequenceDiagram
  participant Caller
  participant Provider
  participant Service
  participant Store as Store + Table
  participant Net as Network
  participant FactWriter
  participant Event
  participant Bundle

  Caller->>Provider: get_memory_context(session, query)
  Provider->>Service: infer(now)
  Service->>Service: Evidence — the facts plus the clock
  Service->>Store: load()
  Store-->>Service: the stored cells, or none
  Service->>Net: Fallback then posterior(evidence)
  Net-->>Service: Posterior
  Service->>Store: observe() per fully observed learnable cell
  Service->>FactWriter: store_inferred(one CONTEXT Fact)
  FactWriter-->>Service: the stored or updated Fact
  Service->>Event: emit context.inferred
  Service-->>Provider: Posterior
  Provider->>Bundle: context = Posterior
  Bundle-->>Caller: MemoryContext
  Note over Provider,Bundle: a failure in any step degrades the "context" dimension only
```

## State machines

### CPT cell

A cell is invisible until it has been observed enough: below the threshold the
network uses the hand-written prior and the stored counts do not move the
answer at all. Counts only ever grow — the online update is an increment, never
a reset — so the machine has no way back.

```mermaid
stateDiagram-v2
  %% CPT cell
  [*] --> prior-only : no bn_cpts row
  prior-only --> learning : the first observed turn writes the cell
  learning --> learning : each observed turn increments counts
  learning --> learned : samples_seen reaches SAMPLE_THRESHOLD
  learned --> learned : each observed turn increments counts
  note right of learned : contributes counts / sum(counts)
  note right of learning : contributes exactly the hand-written prior
```

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|
| 1 | `CPT cell` | + | #206/#207 add the hand-crafted network and the `bn_cpts` table: only `location` and `activity` are learned, and a cell below the threshold contributes exactly its prior | https://github.com/salvatorebottiglieri/botti-agent/issues/207 |
| 2 | `Posterior` | + | #206/#208 deliver the kernel and the evidence mapping: the posterior is a distribution over the five `ContextState` values, equal to a brute-force enumeration of the joint | https://github.com/salvatorebottiglieri/botti-agent/issues/206 |
| 3 | `Service` | + | #209 adds the one orchestration and the online Dirichlet update: the counts are read before they are incremented, and the two labelled periods pin the hand-written `user_state` table | https://github.com/salvatorebottiglieri/botti-agent/issues/209 |
| 4 | `FactType` | ~ | #210 adds `CONTEXT = "context"` (additive; `facts.type` has no `CHECK`), so the posterior is a Fact with a confidence rather than a parallel store (ADR-0026 § Decision 3) | https://github.com/salvatorebottiglieri/botti-agent/issues/210 |
| 5 | `FactWriter` | + | #210 adds `FactStore.store_inferred`, the only writer of a fact's confidence outside the evidence engine: it refuses every type but `CONTEXT` and upserts one row per posterior (invariant 4, invariant 5) | https://github.com/salvatorebottiglieri/botti-agent/issues/210 |
| 6 | `Event` | + | #210 adds `context.inferred` with salience 0.3, carrying the same payload contract as the Fact | https://github.com/salvatorebottiglieri/botti-agent/issues/210 |
| 7 | `Bundle` | + | #210 adds `MemoryContext.context`, the fifth dimension, degraded like the other four (invariant 6) | https://github.com/salvatorebottiglieri/botti-agent/issues/210 |
| 8 | `Prompt` | ~ | #210 renders one system message from `Line` right after the ambient block, and no message when there is no posterior | https://github.com/salvatorebottiglieri/botti-agent/issues/210 |

## Notes

The model describes the running system: `main.py` constructs the service with the
`PostgresCPTStore`, the `FactStore` and the memory `EventEmitter`, hands it to
`ContextProvider`, and every reasoning step therefore reads the posterior once,
writes one `context.inferred` fact, increments the observed cells of `bn_cpts` and
publishes one event.

Two things the diagrams deliberately leave out. The posterior is *turn-weighted,
not dwell-weighted*: the update runs inside `get_memory_context`, once per turn,
so a place left all day counts once per turn rather than once per hour (ADR-0026 §
Consequences). And absence is marginalisation: there is no `unknown` value on any
node, and an unobserved node is summed out by the elimination rather than given a
default. The `ContextPosterior` itself has no lifecycle: it is rebuilt from the
evidence at that instant and replaced wholesale, and its `distribution` always sums
to 1 over every `ContextState`, with or without evidence (invariant 1).
