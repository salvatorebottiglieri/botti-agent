---
feature: abduction
repo: salvatorebottiglieri/botti-agent
branch: feat-124-abduction
tracker: #124
---

# Abductive reasoning for context inference

> Tracker: issue #124. The issue carries the design; this file transcribes it into the workflow's spec and falsifies its premises before the phases run.

## Problem Statement

The Bayesian network answers "P(state | evidence)" over a fixed node set, and the logic engine can say whether a candidate explanation entails an observation — but nothing in Cortex proposes the explanations. When the observed evidence is odd (a salience spike at 14:32 on a Tuesday), nothing explains it, and nothing records the possible explanation as a testable, retractable belief.

## Solution

Abduction as the logical complement of the network: the LLM proposes candidate hypotheses ("the user is unwell", "the user works from home"), the logic engine validates that a hypothesis, if true, would entail the observation, and the surviving candidates are stored as low-confidence concepts with `derivation_method="abduction"`. Later evidence confirms or refutes them through the normal confidence path.

## User Stories

1. As the LLM synthesising a response, I receive candidate explanations with the observations they would explain, so I do not have to invent them from raw evidence.
2. As the user, an explanation Cortex is considering is visible as a low-confidence concept, and it disappears if it is refuted.
3. As the maintainer, an invalid explanation is rejected by the engine, not stored and not shown.

## Premises

Measured on 2026-12-09 against `origin/develop@ac94407` by the coordinator, reading and grepping the named files.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The logic engine can validate a derivation end to end | `grep -n "def validate" src/cortex/validation/service.py` | `service.py:16`: `ConceptValidationService.validate(concept_derivation) -> ValidationResult` over `LogicEngine` | Confirmed |
| P2 | A Concept already carries the two fields abduction needs | `grep -n "derivation_method\|confidence" src/cortex/memory/models.py` | `models.py:158` `derivation_method: str`, `:165` `confidence: float = 0.5` | Confirmed |
| P3 | The network's posterior is available as an input to hypothesis generation | `grep -n "class ContextInferenceService" -A20 src/cortex/memory/inference/service.py` | `inference/service.py:48` class, `:64` `async def infer(...)-> ContextPosterior` | Confirmed |
| P4 | Domain events can be published for a new hypothesis | `grep -n "async def publish" src/cortex/events/bus.py` | `bus.py:156`: `async def publish(self, event: BaseEvent) -> None` | Confirmed |
| P5 | No abduction code exists today | `ls src/cortex/memory src/cortex/validation` | `memory/` has `inference/` (the network) and the fact stores; `validation/` has the engine and the concept-validation service; no abduction module | Confirmed |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the published issue #124 is the design; the spec transcribes it and falsifies its premises above |
| 2 · Product review | skip | no UI |
| 3 · System architecture | run | a new pipeline stage with an LLM call, an engine gate, a concept write and an event; module placement against ADR-0022/0023 |
| 4 · Tickets | run | the issue spans hypothesis generation, validation, storage and confirmation; split into tracer bullets |
| 5 · Program design | run | new signatures, a prompt contract, a control-flow path |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

## Model

```mermaid
flowchart LR
    A[reservoir salience spike] --> B[observations: facts + P state from the BN]
    B --> C[LLM: candidate hypotheses]
    C --> D{LogicEngine: does H entail the observation?}
    D -->|no| E[rejected, not stored, not shown]
    D -->|yes| F[Concept derivation_method=abduction, confidence ≈ 0.4]
    F --> G[concept.abduced event]
    H[later evidence: calendar WFH, chat] --> I[normal confidence update]
    F --> I
    I -->|refuted| J[retracted]
```

### Lifecycle inventory

| Entity | States | Triggered by |
|---|---|---|
| Abduced hypothesis | proposed → validated → stored (low confidence) → confirmed (higher) · refuted (retracted) | engine verdict, then later evidence |

### Sequence

The stage has four participants: the loop, the abducer, the engine and the two
stores. The model is in the prompt, the verdict is the engine's, and the write
happens only after `accepted`.

```mermaid
sequenceDiagram
    participant Loop as _abduction_loop (main)
    participant Ab as AbductionService
    participant BN as ContextInferenceService
    participant Gate as AbductionGate
    participant Eng as ConceptValidationService / LogicEngine
    participant Mem as FactStore + ConceptRepository
    participant Bus as EventEmitter

    Loop->>Loop: newest LOCATION / ACTIVITY / CALENDAR fact
    alt no new observation
        Loop-->>Loop: do nothing this pass
    end
    Loop->>BN: infer()
    BN-->>Loop: ContextPosterior (or raises: skip the prompt line)
    Loop->>Ab: abduce(observation, background, posterior)
    Ab->>Ab: abduction_prompt(...)
    Ab->>Ab: LLM chat -> strict JSON -> [Hypothesis]
    loop each hypothesis (max 3)
        Ab->>Gate: judge(observation, hypothesis, background)
        Gate->>Eng: load_facts(background minus the observation)
        Gate->>Eng: validate([rules..., hypothesis, observation])
        Eng-->>Gate: valid / rejected
        Gate->>Eng: validate([rules..., observation])
        Eng-->>Gate: valid -> redundant, reject
        alt accepted
            Gate-->>Ab: HypothesisVerdict(accepted)
            Ab->>Mem: add_fact(belief, source=llm, strength=ABDUCTION_PRIOR)
            Mem-->>Ab: stored Fact (confidence from the evidence engine)
            Ab->>Mem: ConceptRepository.store(explanation)
            Ab->>Bus: emit concept.abduced
        else rejected
            Gate-->>Ab: HypothesisVerdict(rejected, reason)
            Note over Ab: nothing is stored, nothing is shown
        end
    end
    Ab-->>Loop: the stored beliefs
```

## Tickets

Published as sub-issues of #124, in dependency order. Work the frontier: a ticket can start as
soon as its blockers are done.

- #217 — the gate: `fact_atom`/`sanitize_value` public helpers, `Hypothesis`/`HypothesisVerdict`, `AbductionGate.judge` (entailment + necessity, the observation never its own axiom). Blocked by: none.
- #218 — the prompt and the response parser: `abduction_prompt`, `parse_hypotheses` (strict JSON, caps, no confidence in the schema). Blocked by: #217.
- #219 — `AbductionService.abduce`: LLM → parse → judge → belief `Fact` + explanation `Concept` + `concept.abduced`; low confidence, justification, idempotence, malformed/provider failure. Blocked by: #217, #218.
- #220 — confirmation and refutation through the normal paths: the evidence engine raises the belief's confidence on a later fact, retraction soft-deletes it and invalidates the explanation, no second confidence writer. Blocked by: #219.
- #221 — the stage runs: `EventTypes.CONCEPT_ABDUCED`, `_abduction_loop` and the wiring in `main.py`, the as-built model. Blocked by: #219.

## System Architecture

Modules: `cortex.validation.abduction_prompt` (the prompt and the parser),
`cortex.validation.abduction_gate` (the two engine calls) and
`cortex.validation.abduction_service` (the one orchestration) — three sub-modules of
`cortex.validation` beside the engine they use (ADR-0028 § Decision 6, split by #224).
It adds no stored table: the candidate is a row in `facts` and a row
in `concepts`, both existing (`003_facts.sql`). It adds one event type (`concept.abduced`), three
entries in the validation module's protected contract in `pyproject.toml`, and one background loop in
the composition root. The other
half of the decision is what it does *not* add: no new dependency, no new table, no second
confidence writer — the belief's confidence is the evidence engine's (ADR-0013), and the
observation is judged by the one `LogicEngine` (ADR-0007).

One consequence of the split: the module `cortex.validation.abduction_prompt` and the function
`abduction_prompt` the door exports cannot share an attribute name, so once the door has imported,
`cortex.validation.abduction_prompt` resolves to the function; internal callers use
`from cortex.validation.abduction_prompt import …`.

### Module map

| Module | Bounded context (`CONTEXT.md`) | Published interface | Owns (stored data) | Depends on | Publishes events |
|---|---|---|---|---|---|
| validation | Symbolic validation — abduction | `AbductionService`, `AbductionGate`, `Hypothesis`, `HypothesisVerdict`, `abduction_prompt`, `fact_atom`, `ground_atom` (from `cortex.validation`) | — | memory (`FactStore`, `ConceptRepository`, models), llm (`LLMClient`), events (`EventEmitter`), shared | `concept.abduced` — new |
| memory | Memory — the belief and the explanation | unchanged (`FactStore.add_fact`, `ConceptRepository.store`, `invalidate_from_fact`) | `facts` (the abduced belief), `concepts` (the explanation) | db, events | — |
| events | System events | `EventTypes.CONCEPT_ABDUCED` — a new member | — | — | — |
| main / cli | Composition root | — | — | validation (constructs the service and the loop) | — |

```mermaid
flowchart LR
  main --> validation
  main --> memory
  validation --> memory
  validation --> llm
  validation --> events
  validation -. concept.abduced .-> events
```

One edge is new: `validation --> memory` at runtime. It is not a new cycle: `memory` imports
`validation` only under `TYPE_CHECKING` (`context_provider.py`), which `exclude_type_checking_imports`
drops, so `acyclic_siblings` stays green. The opposite placement (`cortex.memory.abduction` importing
the engine) *would* close the cycle, which is why the module sits in `validation` (ADR-0028 §
Decision 6). The validation module gains its protected contract, with the three abduction modules
added to it — importers `cortex.validation`, `cortex.main`, `cortex.cli` — so the gate cannot be
reached from another module.

### Data model

No new table and no migration. Two existing rows per accepted candidate:

```sql
-- the belief (facts, existing): the row the evidence engine owns
--   type            = 'concept'
--   symbolic_repr   = <hypothesis slug, e.g. 'user.sick'>  -- the dedupe key for confirmation
--   natural_lang_repr = 'The user may be unwell (explains: At home)'
--   payload         = {'derivation_method': 'abduction',
--                      'explains': {'fact_id': <observation id>, 'atom': "location('user','home')"},
--                      'proof_chain': [...]}
--   confidence      = update_rule(0.5, ABDUCTION_PRIOR, 'llm')  -- ≈0.445, never the model's number
--   layer           = 1
--   retracted_at    = NULL until refuted

-- the explanation (concepts, existing): the row the validator owns
--   derivation_method = 'abduction'
--   proof_chain       = '<rules>\n<hypothesis atom>\n<observation atom>'
--   source_facts      = {<observation id>, <belief id>}
--   validated         = TRUE   -- the entailment was validated, not the belief
--   confidence        = the belief's confidence at derivation time (a snapshot)
```

`FactStore.add_fact` overwrites `payload` on an existing row: a confirming fact (which carries its own
payload) replaces `payload.explains` on the belief. That is deliberate and harmless — the *belief* is what
later evidence moves, and the durable justification is the explanation row, whose `proof_chain` and
`source_facts` never change. The invariant below says so instead of pretending the payload is immutable.

`concepts.derivation_method` is `VARCHAR(20)`: `'abduction'` fits. `facts.type` is a `VARCHAR(50)`
with no `CHECK`, so `FactType.CONCEPT` needs no migration. The invariants below are what stop the
snapshot and the belief from disagreeing about *what was judged*: the Concept's proof chain is the
one the gate returned, and its source facts are the two rows it names.

### System invariants

| Invariant (law) | Negation → test | Verified in |
|---|---|---|
| It must always be true that a stored candidate entails its observation: the gate's with-hypothesis chain is valid, and the without-hypothesis chain is not — a hypothesis that explains nothing is rejected | a hypothesis stored although its rule derives the observation from the background alone (a rule with no `hypothesis(...)` in the body, or a chain that smuggled the observation in as a fact), or one stored although its rule does not derive it | `tests/validation/abduction/test_gate.py` |
| It must always be true that the conclusion is the code's: the observation atom is `fact_atom(observation)` and the hypothesis atom is `hypothesis('user', <slug>)`, never a clause the model supplied | a stored proof chain whose final clause is not `fact_atom(observation)`, or one whose hypothesis atom is a string from the response | `tests/validation/abduction/test_gate.py`, `tests/validation/abduction/test_service.py` |
| It must always be true that the observation is not an axiom of its own validation: with the observation Fact in the loaded background, the without-hypothesis call is valid and every hypothesis would be rejected as redundant | a gate that loads the observation fact, proven by the same hypothesis being accepted when the background contains it | `tests/validation/abduction/test_gate.py` |
| It must always be true that a stored belief is low-confidence and that its confidence is not the model's number: the abducer passes `ABDUCTION_PRIOR` as the observation's strength, whatever the response said | a stored belief with `confidence >= 0.5`, or a stored belief whose confidence equals a proposed value the model sent | `tests/validation/abduction/test_service.py` |
| It must always be true that no hypothesis is stored without a justification referencing the observation: **when the belief is written** its `payload.explains.fact_id` is the observation's id and its `payload.proof_chain` ends in the observation atom, its Concept's `source_facts` are exactly the observation and the belief, and **the explanation keeps that observation as a source fact after any later write to the belief** | an abduced Fact written with no observation in its payload, a Concept whose source facts do not contain the observation and the belief, or a Concept that loses the observation after a confirmation | `tests/validation/abduction/test_service.py`, `tests/validation/abduction/test_confirmation.py` |
| It must always be true that abducing is idempotent for a hypothesis that already exists as an active fact: a second pass writes no row and records no evidence, so the model never confirms itself | two abduction passes over the same observation leaving two facts, an updated `natural_lang_repr`, or a changed confidence | `tests/validation/abduction/test_service.py` |
| It must always be true that confirmation raises the belief's confidence through the evidence engine and through nothing else: a later observation with the same `symbolic_repr` upserts the same fact row and the logit update raises its confidence, and no code path writes an abduced fact's confidence directly | a confirming fact that leaves the confidence unchanged, or an abduced belief written through `store_inferred` / with a supplied confidence | `tests/validation/abduction/test_confirmation.py` |
| It must always be true that a refuted belief disappears: retracting the belief soft-deletes it (`is_active()` false) and invalidates the explanation through `invalidate_from_fact`; retracting the observation invalidates the explanation and leaves the belief active | a retracted belief still active, or an explanation still validated after its source fact is retracted | `tests/validation/abduction/test_confirmation.py` |
| It must always be true that the model never breaks a reasoning step: a provider error, a malformed or fenced JSON body, an empty list, more hypotheses than `MAX_HYPOTHESES`, or a clause over the engine's limits yields no write and no exception | a malformed response that raises out of `abduce`, or that stores a row | `tests/validation/abduction/test_service.py` |
| It must always be true that what the model sees is the observation, the posterior and the background, and nothing else: the prompt carries the observation's natural and symbolic forms and the posterior line only when a posterior exists | a prompt without the observation, a prompt with a posterior line when `posterior is None`, or a background fact leaking from outside the injected list | `tests/validation/abduction/test_prompt.py` |
| It must always be true that the abducer is reached only through its published door: `cortex.validation.abduction_gate`, `cortex.validation.abduction_prompt` and `cortex.validation.abduction_service` are imported by `cortex.validation`, `cortex.main` and `cortex.cli` only | an import of any of the three abduction modules from any other module | `pyproject.toml` contract *validation internals are private to validation*, run by `uv run lint-imports` in CI |

### Architecture notes

- **Why two rows and not one.** The belief's confidence must move after the write, and the only
  writer of a Fact's confidence is the evidence engine (ADR-0013). A Concept's confidence has one
  writer today — `ConceptRepository.store` — so a confirmation path on the Concept alone would be a
  second mechanism. The split is the repo's own: the Fact is what the engine owns, the Concept is
  the validated explanation with its proof chain (ADR-0007). ADR-0028 § Decision 2 records the
  rejected alternatives.
- **The gate is `validate` twice.** The with-hypothesis chain proves entailment; the
  without-hypothesis chain proves the hypothesis is *necessary* — the negation of the vacuous
  "explanation" that the observation already follows. Both calls go through
  `ConceptValidationService`, so the trusted grammar, the sanitisation and the conflict check are
  the ones `validate_derivation` already enforces.
- **The observation is excluded from the axioms.** It is the puzzle, not a premise: loaded as a
  fact, it answers `ask` by itself and the necessity call would be valid for every hypothesis.
- **Confirmation is the normal write path.** A calendar "WFH" or a chat message extracted as
  `user.sick` reaches `FactStore.add_fact`, which dedups on `symbolic_repr`, records the evidence and
  recomputes the confidence. The abducer never records evidence for a hypothesis that already exists
  as an active fact, so re-running abduction cannot raise its own abduced belief.
- **Cost.** One short prompt (the observation, ≤20 background facts, one posterior line) and up to
  three engine gate runs per pass, at most once per `ABDUCTION_INTERVAL_SECONDS` and only when a new
  observation exists. No new dependency, no training, no table.
- **Fail-open.** The loop catches every exception and retries next interval, like the pattern scan:
  a dead provider or a corrupt fact costs a pass, not the process. Inside the service, a malformed
  response is not an exception at all — it is no candidates.

## Delivery

PR: https://github.com/salvatorebottiglieri/botti-agent/pull/222 (one PR for the feature, against
`develop`; not merged by the implementing agent). Model: `docs/models/abduction.md`. Mutation:
matrix `abduction-mutation` (control red, 11/11 `pinned`).

- #217 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/222 · Model: docs/models/abduction.md · Mutation: abduction-mutation
- #218 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/222 · Model: docs/models/abduction.md · Mutation: abduction-mutation
- #219 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/222 · Model: docs/models/abduction.md · Mutation: abduction-mutation
- #220 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/222 · Model: docs/models/abduction.md · Mutation: abduction-mutation
- #221 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/222 · Model: docs/models/abduction.md · Mutation: abduction-mutation

