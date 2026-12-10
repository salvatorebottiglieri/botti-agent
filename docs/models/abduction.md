---
feature: abduction
area: memory
entities: [Abduced belief, Explanation]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/124
---

# Model: abduction

Abduction as built through #217–#221: a periodic pass in the composition root
reads the newest observation, the model proposes candidate explanations, the one
`LogicEngine` judges each of them twice, and only a survivor is written — a
low-confidence belief and the explanation that justifies it. Spec:
`docs/specs/abduction.md`; design: `docs/design/abduction.md`; decision:
ADR-0028.

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Abduced belief` | yes — later evidence with the same `symbolic_repr` raises its confidence through the evidence engine, and retraction soft-deletes it (proposed → stored → confirmed · refuted) | required, see [Abduced belief](#abduced-belief) |
| `Explanation` | yes — `validated` drops to false when a source fact is retracted | required, see [Explanation](#explanation) |
| The observation | no — it is the puzzle the pass reads, never a row abduction writes | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| Loop | symbol | src.cortex.main._abduction_loop | `src/cortex/main.py` |
| Service | symbol | src.cortex.validation.abduction_service.AbductionService.abduce | `src/cortex/validation/abduction_service.py:74` |
| Gate | symbol | src.cortex.validation.abduction_gate.AbductionGate.judge | `src/cortex/validation/abduction_gate.py:33` |
| Prompt | symbol | src.cortex.validation.abduction_prompt.abduction_prompt | `src/cortex/validation/abduction_prompt.py:63` |
| Parser | symbol | src.cortex.validation.abduction_prompt.parse_hypotheses | `src/cortex/validation/abduction_prompt.py:116` |
| fact_atom | symbol | src.cortex.validation.logic_engine.fact_atom | `src/cortex/validation/logic_engine.py` |
| FactWrite | symbol | src.cortex.memory.fact_store.FactStore.add_fact | `src/cortex/memory/fact_store.py` |
| ConceptWrite | symbol | src.cortex.memory.interfaces.ConceptRepository.store | `src/cortex/memory/interfaces.py` |
| Event | entity | src.cortex.events.types.EventTypes | `src/cortex/events/types.py` |
| Abduced belief | entity | src.cortex.memory.models.Fact | `src/cortex/memory/models.py` |
| Explanation | entity | src.cortex.memory.models.Concept | `src/cortex/memory/models.py` |

## Flow

```mermaid
flowchart LR
  Facts[(LOCATION / ACTIVITY / CALENDAR facts)] --> Loop
  Loop[Loop: the newest observation of the three types]
  Loop -->|the observation already handled| Idle[nothing this pass, no prompt]
  Loop -->|a new observation| Infer[ContextInferenceService.infer]
  Loop -->|the recent facts, capped| Service
  Infer -->|ContextPosterior, or none when it fails| Service
  Service[Service: AbductionService.abduce] --> Prompt
  Prompt[Prompt: abduction_prompt] --> Model[(LLMClient.chat)]
  Model --> Parser[Parser: parse_hypotheses]
  Parser -->|at most three candidates| Gate
  Gate[Gate: AbductionGate.judge] --> Atom[fact_atom: the observation atom, built by code]
  Gate -->|entails the observation and is necessary| FactWrite
  Gate -->|rejected| Dropped[nothing stored, nothing shown]
  FactWrite[FactWrite: FactStore.add_fact] --> Belief[Abduced belief]
  FactWrite --> ConceptWrite[ConceptWrite: ConceptRepository.store]
  ConceptWrite --> Explanation[Explanation]
  Service --> Event[Event: concept.abduced]
  Evidence[Later evidence: same symbolic_repr] --> Belief
  Retraction[Retraction of the belief] --> Belief
  Retraction --> Explanation
  ObservationRetraction[Retraction of the observation] --> Explanation
```

### Sequence

The pass is one prompt and up to three gate verdicts; the observation is the
newest of the three evidence types, and a pass with nothing newer does not reach
the model at all.

```mermaid
sequenceDiagram
  participant Loop as Loop (main)
  participant BN as ContextInferenceService
  participant Ab as Service: AbductionService.abduce
  participant Prompt as abduction_prompt
  participant LLM as LLMClient
  participant Parser as parse_hypotheses
  participant Gate as AbductionGate.judge
  participant Atom as fact_atom + LogicEngine
  participant Mem as FactWrite + ConceptWrite
  participant Bus as EventEmitter

  Loop->>Loop: newest LOCATION / ACTIVITY / CALENDAR fact
  alt no new observation
    Loop-->>Loop: do nothing this pass
  else a new observation
    Loop->>BN: infer()
    BN-->>Loop: ContextPosterior (or raises: the pass loses the line, not itself)
    Loop->>Ab: abduce(observation, background, posterior)
    Ab->>Prompt: observation + background + posterior
    Prompt-->>Ab: the messages
    Ab->>LLM: chat(messages)
    LLM-->>Ab: ChatResult (or raises: no candidates)
    Ab->>Parser: parse_hypotheses(content)
    Parser-->>Ab: [Hypothesis] (malformed is [])
    loop each candidate
      Ab->>Gate: judge(observation, hypothesis, background)
      Gate->>Atom: the observation atom and hypothesis('user', slug)
      Atom-->>Gate: the two atoms the engine is asked to derive
      Gate-->>Ab: HypothesisVerdict (accepted, or rejected with a reason)
    end
    Ab->>Mem: add_fact(belief) then store(explanation)
    Ab->>Bus: concept.abduced
    Ab-->>Loop: the stored beliefs
  end
```

## State machines

### Abduced belief

The belief is a `facts` row whose confidence has one writer, the evidence engine
(ADR-0013). Abduction writes it at `ABDUCTION_PRIOR` — below the 0.5 prior, so
only real evidence can raise it — and later evidence with the same
`symbolic_repr` upserts the same row. Retraction soft-deletes it, and
`invalidate_from_fact` drops the explanation that named it.

```mermaid
stateDiagram-v2
  %% Abduced belief
  [*] --> proposed : the model proposes a candidate
  proposed --> rejected : no entailment, or the hypothesis is redundant
  rejected --> [*] : nothing stored, nothing shown
  proposed --> stored : the engine accepts, the belief is written low-confidence
  stored --> confirmed : later evidence with the same symbolic_repr
  confirmed --> confirmed : each further confirming observation
  stored --> refuted : retraction soft-deletes the belief
  confirmed --> refuted : retraction soft-deletes the belief
  refuted --> [*] : the slug is free again for a later pass
```

### Explanation

The explanation is written once with the judged chain and never rewritten; the
only thing that moves is its `validated` flag, which `invalidate_from_fact`
drops when either source fact is retracted. It never returns to validated: the
cascade has no inverse, and the surviving justification is the explanation's own
proof chain and `source_facts` (spec invariant 5).

```mermaid
stateDiagram-v2
  %% Explanation
  [*] --> validated : the engine accepts, the judged chain is stored
  validated --> invalidated : a source fact is retracted
  invalidated --> [*] : the flag never returns to validated
```

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|
| 1 | `Gate` | + | #217 adds the gate: the with-hypothesis chain must validate and the without-hypothesis chain must not, with the observation kept out of the axioms; the atoms are built by code, never by the model | https://github.com/salvatorebottiglieri/botti-agent/issues/217 |
| 2 | `fact_atom` | ~ | #217 makes the engine's own atom resolution public, so the conclusion the gate asks for is the one `load_facts` would load | https://github.com/salvatorebottiglieri/botti-agent/issues/217 |
| 3 | `Prompt` | + | #218 fixes what the model sees: the observation in both forms, up to 20 background facts, one posterior line exactly when a posterior exists | https://github.com/salvatorebottiglieri/botti-agent/issues/218 |
| 4 | `Parser` | + | #218 makes a malformed answer no candidates — strict JSON, a fenced body unwrapped, at most `MAX_HYPOTHESES` and `MAX_CLAUSES` — so the model can never break a pass | https://github.com/salvatorebottiglieri/botti-agent/issues/218 |
| 5 | `Service` | + | #219 adds the one orchestration: prompt, parse, judge, then the write — and the idempotence guard that skips a slug already active | https://github.com/salvatorebottiglieri/botti-agent/issues/219 |
| 6 | `Event` | + | #219 adds `concept.abduced` (salience 0.6) with the concept, the belief, the hypothesis and the observation, so a subscriber can tell an abduced belief from a derived concept | https://github.com/salvatorebottiglieri/botti-agent/issues/219 |
| 7 | `Abduced belief` | + | #219 stores the candidate as a `FactType.CONCEPT` fact whose confidence the evidence engine owns; #220 moves it — a confirming fact raises it, a retraction soft-deletes it | https://github.com/salvatorebottiglieri/botti-agent/issues/219 |
| 8 | `Explanation` | + | #219 writes the judged proof chain as a `Concept` with the observation and the belief as source facts; #220 invalidates it through `invalidate_from_fact` when either is retracted, so the justification outlives the belief's mutable payload | https://github.com/salvatorebottiglieri/botti-agent/issues/220 |
| 9 | `Loop` | + | #221 starts the pass beside the pattern scan at `ABDUCTION_INTERVAL_SECONDS` (900): one prompt a pass, none when the newest observation is the one already handled, and every failure costs a pass | https://github.com/salvatorebottiglieri/botti-agent/issues/221 |

## Notes

The model describes the running system: `initialize_app` constructs
`AbductionService` over the shared `FactStore`, the memory `ConceptRepository`,
the `LLMClient`, an `AbductionGate` over a fresh `LogicEngine` and an
`EventEmitter` with source `"validation"`, stores it on `CortexApp.abduction` and
starts `_abduction_loop` as `CortexApp.abduction_task`. The loop holds the last
observation it handled in memory only, so a restart re-examines the newest
observation once — harmless, because a hypothesis whose slug is already an active
fact is never written again (ADR-0028 § Decision 3).

Two things the diagrams deliberately leave out. The two write paths (`FactWrite`,
`ConceptWrite`) are unchanged by the feature: the belief is an ordinary fact whose
confidence the evidence engine computes, and the explanation is an ordinary
concept stored with its judged chain — abduction adds no table and no confidence
writer. And the explanation's `confidence` is a snapshot of the belief at
derivation time, not a live number: the belief moves, the snapshot does not, and
the proof chain plus `source_facts` are what stay true after any later write
(spec invariant 5).
