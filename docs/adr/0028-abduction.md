# Abduction: the engine judges the explanations the model proposes

## Status

Accepted (2026-12-10). Implemented by #124. Spec: `docs/specs/abduction.md`.
Design: `docs/design/abduction.md`. Vocabulary: `CONTEXT.md` (`## Memory`:
*Abduced hypothesis*, *Abduction gate*).

## Context

The logic engine answers "does this derivation follow?" and the Bayesian network
answers "P(latent state | evidence)" (ADR-0007, ADR-0026). Neither proposes the
missing fact that would *explain* an observation. That is abduction: given an
observation, which hypothesis, if true, would make it follow?

Issue #124 asked for the LLM to propose hypotheses and the logic engine to judge
them, storing the survivors as low-confidence, retractable beliefs. Its premises
were checked against `origin/develop@ac94407`; all five hold (P1–P5 in the spec),
so this record does not repair a false premise — it fixes the four contract
questions the issue left open:

1. **How does "H entails O" become a Datalog question the existing engine
   answers**, given that O is already a stored fact — the trivially-entailed
   answer is not the question?
2. **What is stored** — the issue says `Concept(derivation_method="abduction")`,
   but nothing in the repo raises a Concept's confidence after it is written.
3. **Where the stage runs**, so that it is end to end without an LLM call per
   reasoning step.
4. **What the model sees and returns**, so the model proposes and never judges.

## Decision 1 — the gate is two engine calls; the conclusion is built by code

`ConceptValidationService.validate(derivation)` is called twice with the same
loaded background facts:

- *with* the hypothesis: `proof_chain = [*bridging_rules, hypothesis_atom,
  observation_atom]` must be **valid** — the hypothesis, if true, entails the
  observation;
- *without* the hypothesis: `proof_chain = [*bridging_rules, observation_atom]`
  must be **invalid** — otherwise the hypothesis explains nothing (the
  observation already follows, or the chain smuggled the conclusion in as a
  fact). A hypothesis that is true but redundant is rejected as non-explanatory.

The **observation atom and the hypothesis atom are serialised by code**, with
`ground_atom`: the hypothesis is always `hypothesis('user', <slug>)`, and the
observation atom is the one the engine loads for the observation Fact (a new
public `fact_atom` resolves the `symbolic_repr`/`type`/`payload` fallbacks the
engine already applies). The model never names the conclusion, so it cannot
choose what it is asked to prove.

The engine is loaded with the background facts **minus the observation's own
fact**. This is not a detail: with the observation as an axiom, the
without-hypothesis call is valid by construction (a loaded ground fact answers
`ask`), and every hypothesis would be rejected as redundant. Measured on the
real engine while writing this record: `valid=True` for the no-hypothesis chain
with the observation loaded, `valid=False` without it.

Rejected: an abduction mode inside `LogicEngine` (the engine would gain a second
notion of "valid", and its `validate_derivation` contract — the trusted,
tested one — would have to be understood differently depending on a flag); a
bespoke entailment checker (a second parser, a second source of truth for the
grammar, and the sanitisation that makes PyDatalog safe would have to be
re-implemented).

Consequence: accepted hypotheses are provably non-vacuous, and the whole gate is
the existing validation seam — `load_facts` + `validate`, no new engine API
besides two pure helpers.

## Decision 2 — a candidate is stored as a Fact *and* a Concept

The **Fact** is the belief: `FactType.CONCEPT`, `symbolic_repr` = the
hypothesis slug, `payload = {"derivation_method": "abduction", "explains":
{"fact_id", "atom"}, "proof_chain"}`, written through `FactStore.add_fact`. Its
confidence is the evidence engine's (ADR-0013): strength `ABDUCTION_PRIOR` from
source `llm`, so ~0.445, not the model's number. Later evidence with the same
`symbolic_repr` (a calendar "WFH", a chat message extracted as `user.sick`)
upserts the same row and the engine raises the confidence — *the* normal path,
no second mechanism.

The **Concept** is the explanation: `derivation_method="abduction"`,
`proof_chain` = the judged chain, `source_facts = [observation, belief]`,
`validated=True` (the entailment was validated), `confidence` = the belief's
confidence at derivation time. Retracting either source fact invalidates it
through the existing `invalidate_from_fact` cascade.

Rejected: **Concept alone**, the issue's literal shape. A Concept's confidence
has exactly one writer today — whoever calls `ConceptRepository.store` — so
"confirmation raises the confidence" would need a second writer on concepts (a
parallel evidence table, or a bespoke update rule). That is the mechanism the
work forbids. **Fact alone**: it drops `derivation_method` and the queryable
proof chain the concepts table already provides, and makes the issue's own
acceptance criterion ("stored candidates are low-confidence and retractable")
depend on a JSON payload with no schema. **A new table**: the parallel store the
issue forbids.

Consequence, stated: retracting the belief soft-deletes it and invalidates the
explanation, while retracting the observation invalidates the explanation and
leaves the belief — the belief is about the user, not about the observation, and
a fact→fact retraction cascade would be a second mechanism. The Concept's
`confidence` is a snapshot of the belief at derivation time, not a live number —
the Fact is the live belief. The two are
not kept equal after confirmation, and no reader pretends otherwise. A
confirming write also replaces the belief's `payload` (that is `add_fact`'s
existing dedup-on-write rule), so the justification the belief carried is not
permanent; the Concept — proof chain and `source_facts` — is, and the invariant
in the spec says exactly that.

## Decision 3 — the stage is a periodic loop in the composition root

`_abduction_loop` starts beside `_pattern_scan_loop`, with
`ABDUCTION_INTERVAL_SECONDS` (900 s). Each pass reads the newest active fact of
the three evidence types the network already reads (LOCATION, ACTIVITY,
CALENDAR); if it is the observation the last pass already handled, the pass does
nothing. A pass that finds a new observation asks `ContextInferenceService` for
the posterior, proposes hypotheses, judges them and stores the survivors.

Rejected: calling abduction from `ContextProvider.get_memory_context()` (an LLM
call on every reasoning step, against every cost decision in the repo); a
subscription to each sensory event (an LLM call per ping); gating on the
reservoir's salience (`LearningModule.get_salience()` is unavailable in
production: `LearningModule` is never constructed and no readout is registered —
measured by `grep -rn "LearningModule" src/cortex`), so the research doc's
"salience spike" trigger has no signal behind it today.

Consequence: abduction runs at scan rate, not at event rate, and an installation
that restarts re-abduces the newest observation once — harmless, because a
hypothesis whose `symbolic_repr` is already an active fact is never written
again (invariant 5).

## Decision 4 — the model returns strict JSON; the prompt carries what it needs

Response: `{"hypotheses": [{"symbolic_repr", "natural_lang_repr",
"proof_chain"}]}`, at most `MAX_HYPOTHESES` (3) used, each proof chain at most
`MAX_CLAUSES` (the engine's own limit). A malformed response, a provider error
or an empty list yields no write and no exception. `symbolic_repr` is the
belief's identity (`user.sick`, the fact-extraction convention) and the dedupe
key for later confirmation; `proof_chain` holds the bridging clauses (rules with
a body) whose head is the observation atom and whose body names
`hypothesis('user', <same slug>)`.

Prompt (`abduction_prompt(observation, background, posterior)`): the system
contract with the JSON shape and the `hypothesis(...)` convention, then one user
message with the observation (natural language + symbolic form), the posterior
line when one exists (`P(state)=…`, rendered by the existing
`render_context`-style format), and up to `MAX_CONTEXT_FACTS` (20) background
facts, symbolic and natural.

Rejected: free-form Datalog from the model (it would name the conclusion, and
every hypothesis would be its own proof); a confidence in the schema (CONTEXT.md
is explicit that a model's confidence in itself is not calibrated, so the
abduction strength is a constant).

## Decision 5 — `concept.abduced` is a new event; `concept.validated` is not reused

`EventTypes.CONCEPT_ABDUCED = "concept.abduced"`, payload
`{"concept_id", "fact_id", "hypothesis", "observation_fact_id", "proof_chain",
"confidence", "timestamp"}`, published through `EventEmitter` with
`ABDUCTION_SALIENCE` (0.6).

Rejected: reusing `concept.validated` — that event says "a derivation passed the
validator", which is true of an abduced explanation, but its payload has no
observation, and a subscriber would not be able to tell an abduced belief from a
derived concept. A new type is additive and the enum is free text.

Consequence: a subscriber can react to "Cortex is considering an explanation"
without parsing a payload it does not understand.

## Decision 6 — the module is `cortex.validation.abduction`, behind the validation door

The gate and the service live beside the engine they use. `cortex.validation`
already imports Memory (`memory.models`, `memory.interfaces`), so the opposite
placement — `cortex.memory.abduction` importing the engine — is a sibling cycle
the `acyclic_siblings` contract refuses. The validation module already carries
a protected contract (ADR-0023); `cortex.validation.abduction` is added to it
(importers: `cortex.validation`, `cortex.main`, `cortex.cli`), the same shape the
memory contract gives `cortex.memory.inference`.

Rejected: a new top-level module (a `layers` entry, an `acyclic_siblings`
ancestor, a protected contract and a `shared` forbidden-list line for one
sub-package); putting it in `cortex.learning` (abduction is not learning, and the
reservoir is not part of its trigger).

Consequence: no new layer, no new dependency, one more protected module in a
contract that already exists.

## Sign-off

The owner approved the phase plan that puts these decisions in an ADR —
`docs/specs/abduction.md` § Phase plan, 2026-12-09 — *"Approved: 2026-12-09,
owner in chat — 'voglio che tu faccia da orchestratore automatico dove possibile
... le issue attualmente aperte fino a esaurirle' and 'ogni agente deve usare il
workflow ovviamente'"* — the same authorisation ADR-0026 records for the
complementary stage. The spec's § Premises P1–P5 record that no premise was
falsified; § Architecture notes records each consequence above before the code.

## Amendments

Append-only: the records above stand as accepted. This section names the
statements this work extends, instead of editing them in place.

- **Decision 6** — "the module is `cortex.validation.abduction`" is now **three**
  sibling modules: `cortex.validation.abduction_prompt` (the prompt and the
  parser), `cortex.validation.abduction_gate` and
  `cortex.validation.abduction_service` — split by #224. The decision stands:
  they live inside `cortex.validation`, are reached only through its door, and
  join the same protected contract, with the same importers.
