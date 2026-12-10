# Program design: abductive reasoning for context inference (#124)

Spec: `docs/specs/abduction.md`. Decision: `docs/adr/0028-abduction.md`.
Tickets: #217 (gate), #218 (prompt + parser), #219 (service), #220 (confirmation and
refutation), #221 (the loop and the wiring).

The shape in one paragraph: a periodic pass in the composition root reads the newest
`LOCATION` / `ACTIVITY` / `CALENDAR` fact. When it is new, `AbductionService.abduce()` asks the
model for candidate explanations through `abduction_prompt`, parses the strict-JSON answer with
`parse_hypotheses`, and hands each candidate to `AbductionGate.judge`. The gate calls the existing
`ConceptValidationService` twice — with the hypothesis, then without it — and only an accepted
candidate is written: the belief through `FactStore.add_fact` (the evidence engine owns its
confidence), the explanation through `ConceptRepository.store` (the proof chain the engine judged),
the announcement through `EventEmitter.emit` (`concept.abduced`). Nothing in Memory changes; the
whole feature is one sub-module of Validation behind the module's protected contract, one event name
and one loop.

## The gate

```
judge(observation, hypothesis, background):
    observation_atom = fact_atom(observation)              # None -> rejected: not an atom
    hypothesis_atom  = ground_atom("hypothesis", "user", sanitize_value(h.symbolic_repr))
    supporting       = [c for c in h.proof_chain if normalise(c) != normalise(hypothesis_atom)]
    with_h    = validate([*supporting, hypothesis_atom, observation_atom])
    without_h = validate([*supporting, observation_atom])
    accepted = with_h.valid and not without_h.valid
```

`validate` is `ConceptValidationService.validate`, over axioms loaded with
`ConceptValidationService.load_facts([f for f in background if f.id != observation.id])`. The
subtraction is load-bearing: with the observation in the axioms, `without_h` is valid by
construction and every hypothesis is rejected as redundant. Measured against the real engine before
this design: `without_h.valid` is `False` alone, `True` once the observation is loaded.

`with_h` proves the hypothesis *entails* the observation; `not without_h.valid` proves the
hypothesis is *necessary* — a bridging rule that fires from the background alone, or a chain that
smuggled the conclusion in as a fact, explains nothing and must not be stored. Both verdicts are the
engine's; the model only proposed the rule and the slug.

## The two rows

The **belief** is a `Fact` written by `FactStore.add_fact`:

```
type = FactType.CONCEPT              layer = 1
symbolic_repr = hypothesis slug      confidence = update_rule(0.5, ABDUCTION_PRIOR, "llm")  ≈ 0.445
payload = {"derivation_method": "abduction",
           "explains": {"fact_id": <observation id>, "atom": <observation atom>},
           "proof_chain": [...]}
```

The **explanation** is a `Concept` written by `ConceptRepository.store`: `derivation_method =
"abduction"`, the judged `proof_chain`, `source_facts = [observation, belief]`, `validated = True`,
`confidence` = the stored belief's. A later fact with the same `symbolic_repr` upserts the belief and
the evidence engine raises its confidence; retracting either source fact invalidates the explanation
through the existing cascade. No new table, no new column, no confidence writer.

## Where the loop runs

`_abduction_loop` starts beside `_pattern_scan_loop` (`ABDUCTION_INTERVAL_SECONDS = 900`). A pass
reads the newest active fact of the three evidence types; if it is the observation the last pass
handled, the pass returns without an LLM call. Otherwise it asks `ContextInferenceService.infer()`
for the posterior (a failure costs the prompt line, not the pass) and calls `abduce`. Every
exception is logged and retried next interval, the way the pattern scan and the sweep already do.

## Decisions

## Decision — a candidate is a Fact *and* a Concept

**Choice.** The belief (confidence owned by the evidence engine) and the explanation
(`derivation_method="abduction"`, the judged proof chain, the observation as a source fact) are two
rows, written in that order.

**Rejected.** Concept alone — the issue's literal shape: a Concept's confidence has one writer
(`ConceptRepository.store`), so confirmation would need a second confidence mechanism (a parallel
evidence table or a bespoke update rule), which the work forbids. Fact alone — it drops
`derivation_method` and the queryable proof chain, and reduces the justification to an unvalidated
JSON payload. A new table — the parallel store the issue forbids.

**Consequences.** The Concept's `confidence` is a snapshot of the belief at derivation time, not a
live number; the Fact is the live belief. A failed Concept write leaves the belief, which is
self-justifying through `payload.explains`, so there is no half-write whose candidate lacks a
justification.

**Sign-off.** The owner approved the phase plan that delegates these decisions to the ADR and the
design — `docs/specs/abduction.md` § Phase plan, 2026-12-09 — *"Approved: 2026-12-09, owner in chat —
'voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte
fino a esaurirle' and 'ogni agente deve usare il workflow ovviamente'"*. ADR-0028 § Decision 2 is
the record.

## Decision — the stage is a periodic pass, not a reasoning-step call

**Choice.** `_abduction_loop`, every 900 s, gated on "a new observation exists".

**Rejected.** Calling it from `ContextProvider.get_memory_context()` — an LLM call on every
reasoning step, against every cost decision in the repo. One call per sensory event — an LLM call
per location ping. Gating on the reservoir's salience — the research doc's trigger, unavailable
today: `LearningModule` is never constructed in production and no readout is registered, so
`get_salience()` raises (`grep -rn "LearningModule" src/cortex` finds no construction).

**Consequences.** Abduction runs at scan rate, not at event rate. A restart re-examines the newest
observation once; `abduce` skips a hypothesis whose slug is already an active fact, so the pass is
idempotent and the model cannot confirm itself.

**Sign-off.** Same approval, 2026-12-09; ADR-0028 § Decision 3.

## Decision — the model returns a slug and bridging rules; the code builds the atoms

**Choice.** The response is `{"hypotheses": [{"symbolic_repr", "natural_lang_repr", "proof_chain"}]}`
— no confidence, no conclusion. `symbolic_repr` is the belief's identity and the dedupe key for
later confirmation; `proof_chain` holds the rules whose body names `hypothesis('user', <slug>)`.
The observation atom and the hypothesis atom are serialised by code (`fact_atom`,
`ground_atom` + `sanitize_value`).

**Rejected.** Free-form Datalog hypotheses naming their own conclusion — the model would choose
what it is asked to prove, and the entailment would be its own assertion. A `confidence` field — a
model's confidence in itself is not calibrated (`CONTEXT.md`, *Feedback classifier*), and in this
store it would be a second writer of a belief's confidence.

**Consequences.** A malformed or unhelpful answer is no candidates, never an exception. The
abduction strength is the constant `ABDUCTION_PRIOR`, so every stored belief starts below the
evidence prior and only real evidence can raise it.

**Sign-off.** Same approval, 2026-12-09; ADR-0028 § Decision 4.

## External fixtures

None. The model is a scripted fake in every test — an `LLMClient` stub returning a JSON body, or
raising — and no response of a real provider is captured; the prompt and response contract is
pinned by `tests/validation/abduction/test_prompt.py`. No vendor schema and no file produced by
another tool is read by a test.

## Test plan

Per ticket, red first:

- **#217** — `test_gate.py`: a bridging rule that derives the observation is accepted (and
  `verdict.proof_chain[-1]` is the observation atom); a rule deriving another value is rejected; a
  rule that fires from the background alone is rejected; the same accepted hypothesis is still
  accepted with the observation Fact in the background (the subtraction); a rule contradicting a
  loaded functional fact is rejected with the engine's conflict verdict.
- **#218** — `test_prompt.py`: the observation in both forms, the posterior line present exactly
  when a posterior is passed, only the injected background facts; `parse_hypotheses` on `""`, junk,
  a fenced body, seven hypotheses, an over-long chain.
- **#219** — `test_service.py`: one valid and one invalid candidate → one belief, one explanation,
  one event, and the invalid one leaves nothing; the confidence is below 0.5 and equals no proposed
  number; the payload names the observation; two passes leave one row and one confidence; a raising
  provider, a malformed body and an empty list write nothing.
- **#220** — `test_confirmation.py`: a confirming fact raises the confidence to the engine's own
  recomputation; another slug leaves it unchanged; retraction soft-deletes the belief and
  invalidates the explanation; `store_inferred` refuses the `FactType.CONCEPT` belief.
- **#221** — `test_main_wiring.py`: `initialize_app` starts the loop and exposes
  `cortex.abduction` / `cortex.abduction_task`; the loop reads the three types and calls `abduce`
  once for two passes over one observation; a posterior failure still abduces with `None`; an
  exception is logged and survived.

The mutation manifest targets the laws of the spec: the necessity check, the observation
subtraction, the "already an active fact" skip, the confidence constant, the event payload, the
proof chain's final atom, and the loop's new-observation gate.

```json design
{
  "feature": "abduction",
  "call_stack": {
    "name": "main.initialize_app",
    "children": [
      {"name": "main._abduction_loop", "note": "one pass per interval, only when a new observation exists",
       "children": [
         {"name": "memory.FactRepository.get_by_type", "note": "LOCATION, ACTIVITY, CALENDAR — the newest row of each"},
         {"name": "memory.FactRepository.get_recent", "note": "the background the prompt carries, MAX_CONTEXT_FACTS newest"},
         {"name": "inference.ContextInferenceService.infer", "note": "the posterior line; a failure costs the line, not the pass"},
         {"name": "abduction.AbductionService.abduce", "note": "the one orchestration",
          "children": [
            {"name": "abduction.abduction_prompt", "note": "observation + background + posterior -> messages"},
            {"name": "abduction.parse_hypotheses", "note": "strict JSON, fenced stripped, capped"},
            {"name": "abduction.AbductionGate.judge", "note": "entailment and necessity, per candidate",
             "children": [
               {"name": "logic_engine.fact_atom", "note": "the observation exactly as the engine loads it"},
               {"name": "logic_engine.sanitize_value", "note": "the slug, in the character set PyDatalog transports"},
               {"name": "logic_engine.ground_atom", "note": "the hypothesis atom, built by code"},
               {"name": "validation.ConceptValidationService.load_facts", "note": "background minus the observation"},
               {"name": "validation.ConceptValidationService.validate", "note": "twice: with the hypothesis and without it"}
             ]},
            {"name": "memory.FactRepository.get_by_symbolic_repr", "note": "the idempotence guard: already an active belief"},
            {"name": "memory.FactStore.add_fact", "note": "the belief; confidence is the evidence engine's"},
            {"name": "memory.ConceptRepository.store", "note": "the explanation: derivation_method, proof chain, source facts"},
            {"name": "events.EventEmitter.emit", "note": "concept.abduced, salience 0.6"}
          ]}
      ]}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "src/cortex/validation/abduction.py", "note": "the gate, the prompt, the parser and AbductionService"},
    {"kind": "mod", "path": "src/cortex/validation/logic_engine.py", "note": "fact_atom and sanitize_value become public; no behaviour change"},
    {"kind": "mod", "path": "src/cortex/validation/models.py", "note": "Hypothesis and HypothesisVerdict"},
    {"kind": "mod", "path": "src/cortex/validation/__init__.py", "note": "the door publishes the new names"},
    {"kind": "mod", "path": "src/cortex/events/types.py", "note": "EventTypes.CONCEPT_ABDUCED"},
    {"kind": "mod", "path": "src/cortex/main.py", "note": "ABDUCTION_INTERVAL_SECONDS, _abduction_loop, the service and the task"},
    {"kind": "mod", "path": "pyproject.toml", "note": "the validation protected contract gains cortex.validation.abduction"},
    {"kind": "mod", "path": "CONTEXT.md", "note": "the vocabulary: abduced hypothesis, abduction gate, explanation"},
    {"kind": "add", "path": "docs/models/abduction.md", "note": "the as-built model and the candidate's statechart"},
    {"kind": "add", "path": "tests/validation/abduction/__init__.py", "note": "test package"},
    {"kind": "add", "path": "tests/validation/abduction/test_gate.py", "note": "entailment, necessity, the observation subtraction, conflicts"},
    {"kind": "add", "path": "tests/validation/abduction/test_prompt.py", "note": "what the model sees, what it may return"},
    {"kind": "add", "path": "tests/validation/abduction/test_service.py", "note": "accepted stored, rejected absent, confidence, idempotence, failure"},
    {"kind": "add", "path": "tests/validation/abduction/test_confirmation.py", "note": "confirm through the evidence engine, refute through the soft delete"},
    {"kind": "mod", "path": "tests/unit/test_main_wiring.py", "note": "the loop starts, reads three types, survives"}
  ],
  "signatures": [
    {"module": "src/cortex/validation/logic_engine.py", "language": "python",
     "code": "def sanitize_value(value: object) -> str: ...\n\ndef fact_atom(fact: Fact) -> str | None: ...\n\ndef ground_atom(predicate: str, *values: object) -> str: ..."},
    {"module": "src/cortex/validation/models.py", "language": "python",
     "code": "@dataclass(frozen=True)\nclass Hypothesis:\n    symbolic_repr: str\n    natural_lang_repr: str\n    proof_chain: tuple[str, ...] = ()\n\n\n@dataclass(frozen=True)\nclass HypothesisVerdict:\n    accepted: bool\n    proof_chain: tuple[str, ...] = ()\n    reason: str | None = None"},
    {"module": "src/cortex/validation/abduction.py", "language": "python",
     "code": "def abduction_prompt(\n    observation: Fact,\n    *,\n    background: Sequence[Fact],\n    posterior: ContextPosterior | None,\n) -> list[ChatMessage]: ...\n\n\ndef parse_hypotheses(content: str | None) -> list[Hypothesis]: ...\n\n\nclass AbductionGate:\n    def __init__(self, validation_service: ConceptValidationService) -> None: ...\n\n    def judge(\n        self,\n        observation: Fact,\n        hypothesis: Hypothesis,\n        *,\n        background: Sequence[Fact] = (),\n    ) -> HypothesisVerdict: ...\n\n\nclass AbductionService:\n    def __init__(\n        self,\n        llm_client: LLMClient,\n        *,\n        fact_repository: FactRepository,\n        fact_store: FactStore,\n        concept_repository: ConceptRepository,\n        gate: AbductionGate,\n        emitter: EventEmitter | None = None,\n    ) -> None: ...\n\n    async def abduce(\n        self,\n        observation: Fact,\n        *,\n        background: Sequence[Fact] = (),\n        posterior: ContextPosterior | None = None,\n    ) -> list[Fact]: ..."},
    {"module": "src/cortex/validation/service.py", "language": "python",
     "code": "class ConceptValidationService:\n    def validate(self, concept_derivation: ConceptDerivation) -> ValidationResult: ...\n\n    def load_facts(self, facts: list[Fact]) -> None: ..."},
    {"module": "src/cortex/memory/interfaces.py", "language": "python",
     "code": "class FactRepository(ABC):\n    async def get_by_type(\n        self,\n        fact_type: FactType,\n        *,\n        limit: int = 50,\n        active_only: bool = True,\n    ) -> list[Fact]: ...\n\n    async def get_recent(self, *, limit: int = 20) -> list[Fact]: ...\n\n    async def get_by_symbolic_repr(self, symbolic_repr: str) -> Fact | None: ...\n\n\nclass ConceptRepository(ABC):\n    async def store(self, concept: Concept) -> Concept: ..."},
    {"module": "src/cortex/memory/fact_store.py", "language": "python",
     "code": "class FactStore:\n    async def add_fact(\n        self,\n        fact: Fact,\n        *,\n        source_type: str = \"llm\",\n        source_id: str = \"\",\n    ) -> Fact: ..."},
    {"module": "src/cortex/memory/inference/service.py", "language": "python",
     "code": "class ContextInferenceService:\n    async def infer(self, *, now: datetime | None = None) -> ContextPosterior: ..."},
    {"module": "src/cortex/events/emitter.py", "language": "python",
     "code": "class EventEmitter:\n    async def emit(\n        self,\n        event_type: str,\n        payload: dict[str, Any] | None = None,\n        *,\n        session_id: UUID | None = None,\n        trace_id: str | None = None,\n        salience: float = 0.5,\n    ) -> None: ..."},
    {"module": "src/cortex/main.py", "language": "python",
     "code": "async def initialize_app() -> CortexApp: ...\n\n\nasync def _abduction_loop(\n    abducer: AbductionService,\n    fact_repository: FactRepository,\n    context_inference: ContextInferenceService | None = None,\n) -> None: ..."},
    {"module": "src/cortex/llm/base.py", "language": "python",
     "code": "class LLMClient(ABC):\n    async def chat(self, messages: list[ChatMessage], **kwargs: Any) -> ChatResult: ..."}
  ],
  "data_flow": {
    "nodes": [
      {"id": "main.initialize_app", "module": "src/cortex/main.py", "kind": "mod"},
      {"id": "main._abduction_loop", "module": "src/cortex/main.py", "kind": "new"},
      {"id": "abduction.AbductionService.abduce", "module": "src/cortex/validation/abduction.py", "kind": "new"},
      {"id": "abduction.AbductionGate.judge", "module": "src/cortex/validation/abduction.py", "kind": "new"},
      {"id": "abduction.abduction_prompt", "module": "src/cortex/validation/abduction.py", "kind": "new"},
      {"id": "abduction.parse_hypotheses", "module": "src/cortex/validation/abduction.py", "kind": "new"},
      {"id": "logic_engine.fact_atom", "module": "src/cortex/validation/logic_engine.py", "kind": "new"},
      {"id": "logic_engine.sanitize_value", "module": "src/cortex/validation/logic_engine.py", "kind": "new"},
      {"id": "logic_engine.ground_atom", "module": "src/cortex/validation/logic_engine.py", "kind": "keep"},
      {"id": "validation.ConceptValidationService.load_facts", "module": "src/cortex/validation/service.py", "kind": "keep"},
      {"id": "validation.ConceptValidationService.validate", "module": "src/cortex/validation/service.py", "kind": "keep"},
      {"id": "memory.FactRepository.get_by_type", "module": "src/cortex/memory/interfaces.py", "kind": "keep"},
      {"id": "memory.FactRepository.get_recent", "module": "src/cortex/memory/interfaces.py", "kind": "keep"},
      {"id": "memory.FactRepository.get_by_symbolic_repr", "module": "src/cortex/memory/interfaces.py", "kind": "keep"},
      {"id": "memory.ConceptRepository.store", "module": "src/cortex/memory/interfaces.py", "kind": "keep"},
      {"id": "memory.FactStore.add_fact", "module": "src/cortex/memory/fact_store.py", "kind": "keep"},
      {"id": "inference.ContextInferenceService.infer", "module": "src/cortex/memory/inference/service.py", "kind": "keep"},
      {"id": "events.EventEmitter.emit", "module": "src/cortex/events/emitter.py", "kind": "keep"}
    ],
    "edges": [
      {"from": "main.initialize_app", "to": "main._abduction_loop"},
      {"from": "main._abduction_loop", "to": "memory.FactRepository.get_by_type"},
      {"from": "main._abduction_loop", "to": "inference.ContextInferenceService.infer"},
      {"from": "main._abduction_loop", "to": "memory.FactRepository.get_recent"},
      {"from": "main._abduction_loop", "to": "abduction.AbductionService.abduce"},
      {"from": "abduction.AbductionService.abduce", "to": "abduction.abduction_prompt"},
      {"from": "abduction.AbductionService.abduce", "to": "abduction.parse_hypotheses"},
      {"from": "abduction.AbductionService.abduce", "to": "abduction.AbductionGate.judge"},
      {"from": "abduction.AbductionService.abduce", "to": "logic_engine.sanitize_value"},
      {"from": "abduction.AbductionService.abduce", "to": "memory.FactRepository.get_by_symbolic_repr"},
      {"from": "abduction.AbductionService.abduce", "to": "memory.FactStore.add_fact"},
      {"from": "abduction.AbductionService.abduce", "to": "memory.ConceptRepository.store"},
      {"from": "abduction.AbductionService.abduce", "to": "events.EventEmitter.emit"},
      {"from": "abduction.AbductionGate.judge", "to": "logic_engine.fact_atom"},
      {"from": "abduction.AbductionGate.judge", "to": "logic_engine.ground_atom"},
      {"from": "abduction.AbductionGate.judge", "to": "validation.ConceptValidationService.load_facts"},
      {"from": "abduction.AbductionGate.judge", "to": "validation.ConceptValidationService.validate"}
    ]
  },
  "contracts": [
    {"site": "main.initialize_app",
     "callee": "main._abduction_loop",
     "exits": [
       {"kind": "returns", "type": "an asyncio.Task stored on CortexApp.abduction_task", "handled_at": "src/cortex/main.py:initialize_app creates the task beside the pattern scan"},
       {"kind": "absent", "type": "cannot be absent: the loop is always started, the settings that would disable it do not exist", "handled_at": "src/cortex/main.py:initialize_app"},
       {"kind": "raises", "type": "cannot raise: creating a task is the only call", "handled_at": "src/cortex/main.py:initialize_app"},
       {"kind": "effect", "type": "starts a background pass every ABDUCTION_INTERVAL_SECONDS"}
     ]},
    {"site": "main._abduction_loop",
     "callee": "memory.FactRepository.get_by_type",
     "exits": [
       {"kind": "returns", "type": "list[Fact] per type, newest first", "handled_at": "src/cortex/main.py:_abduction_loop keeps the newest across the three lists"},
       {"kind": "absent", "type": "empty list for a type with no active fact", "handled_at": "src/cortex/main.py:_abduction_loop: no observation, the pass returns"},
       {"kind": "raises", "type": "database exceptions", "handled_at": "src/cortex/main.py:_abduction_loop's except block logs and sleeps to the next interval"},
       {"kind": "effect", "type": "three SELECTs"}
     ]},
    {"site": "main._abduction_loop",
     "callee": "inference.ContextInferenceService.infer",
     "exits": [
       {"kind": "returns", "type": "ContextPosterior", "handled_at": "src/cortex/main.py:_abduction_loop passes it to abduce as the prompt line"},
       {"kind": "absent", "type": "None when no inference service is wired", "handled_at": "src/cortex/main.py:_abduction_loop passes posterior=None and the prompt omits the line"},
       {"kind": "raises", "type": "Exception (repository or CPT store)", "handled_at": "src/cortex/main.py:_abduction_loop catches it, logs, sets posterior=None and still abduces"},
       {"kind": "effect", "type": "may persist one context Fact and emit context.inferred"}
     ]},
    {"site": "main._abduction_loop",
     "callee": "memory.FactRepository.get_recent",
     "exits": [
       {"kind": "returns", "type": "list[Fact] — the newest active facts, any type", "handled_at": "src/cortex/main.py:_abduction_loop passes them to abduce as the prompt's background"},
       {"kind": "absent", "type": "empty list on an empty fact base", "handled_at": "src/cortex/main.py:_abduction_loop: the prompt carries no background line and abduce still runs"},
       {"kind": "raises", "type": "database exceptions", "handled_at": "src/cortex/main.py:_abduction_loop's except block logs and sleeps to the next interval"},
       {"kind": "effect", "type": "one SELECT"}
     ]},
    {"site": "main._abduction_loop",
     "callee": "abduction.AbductionService.abduce",
     "exits": [
       {"kind": "returns", "type": "list[Fact]", "handled_at": "src/cortex/main.py:_abduction_loop logs the count and the loop sleeps"},
       {"kind": "absent", "type": "empty list: nothing accepted, nothing new, no LLM answer", "handled_at": "src/cortex/main.py:_abduction_loop: the pass ends"},
       {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/main.py:_abduction_loop's except block logs and survives to the next interval"},
       {"kind": "effect", "type": "writes the belief and the explanation, emits concept.abduced"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "call": "LLMClient.chat(messages) -> ChatResult  — the provider call, outside the repo",
     "residual": "every provider failure is a ValueError-free empty answer: abduce catches Exception around the call, logs, and returns [] — no candidate, no write, no crash. A response body the parser cannot read is likewise no candidates (parse_hypotheses returns []).",
     "exits": [
       {"kind": "returns", "type": "ChatResult with the hypotheses JSON or any other text", "handled_at": "src/cortex/validation/abduction.py:abduce passes .message.content to parse_hypotheses"},
       {"kind": "absent", "type": "content None", "handled_at": "src/cortex/validation/abduction.py:parse_hypotheses returns [] for None"},
       {"kind": "raises", "type": "Exception (provider, transport, timeout)", "handled_at": "src/cortex/validation/abduction.py:abduce catches it, logs, returns []"},
       {"kind": "effect", "type": "one network call, no store write"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "callee": "abduction.abduction_prompt",
     "exits": [
       {"kind": "returns", "type": "list[ChatMessage]", "handled_at": "src/cortex/validation/abduction.py:abduce passes it to LLMClient.chat"},
       {"kind": "absent", "type": "cannot be absent: the system message and the user message are always built", "handled_at": "src/cortex/validation/abduction.py:abduction_prompt"},
       {"kind": "raises", "type": "cannot raise: string formatting over already-validated Facts", "handled_at": "src/cortex/validation/abduction.py:abduction_prompt"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "callee": "abduction.parse_hypotheses",
     "exits": [
       {"kind": "returns", "type": "list[Hypothesis], at most MAX_HYPOTHESES", "handled_at": "src/cortex/validation/abduction.py:abduce iterates them"},
       {"kind": "absent", "type": "empty list for None, junk, a wrong shape or an empty body", "handled_at": "src/cortex/validation/abduction.py:abduce returns [] without a store write"},
       {"kind": "raises", "type": "cannot raise: every malformed shape is caught and is []", "handled_at": "src/cortex/validation/abduction.py:parse_hypotheses"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "callee": "logic_engine.sanitize_value",
     "exits": [
       {"kind": "returns", "type": "str in the character set PyDatalog transports", "handled_at": "src/cortex/validation/abduction.py:abduce uses it as the belief's symbolic_repr and the hypothesis atom's value"},
       {"kind": "absent", "type": "empty string for a symbolic_repr with no safe character", "handled_at": "src/cortex/validation/abduction.py:abduce passes the slug to the gate, which rejects it with a reason"},
       {"kind": "raises", "type": "cannot raise: it is a regex substitution over str(value)", "handled_at": "src/cortex/validation/logic_engine.py:sanitize_value"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "callee": "abduction.AbductionGate.judge",
     "exits": [
       {"kind": "returns", "type": "HypothesisVerdict", "handled_at": "src/cortex/validation/abduction.py:abduce writes only when verdict.accepted and logs verdict.reason otherwise"},
       {"kind": "absent", "type": "cannot be absent: a verdict is always returned, a rejection carries a reason", "handled_at": "src/cortex/validation/abduction.py:AbductionGate.judge"},
       {"kind": "raises", "type": "cannot raise: validate() reports a bad chain as a verdict, and the gate catches nothing else it can raise", "handled_at": "src/cortex/validation/abduction.py:AbductionGate.judge"},
       {"kind": "effect", "type": "loads the engine's axioms and clears them; no store write"}
     ]},
    {"site": "abduction.AbductionGate.judge",
     "callee": "logic_engine.fact_atom",
     "exits": [
       {"kind": "returns", "type": "str — the ground atom the engine loads for the observation", "handled_at": "src/cortex/validation/abduction.py:judge uses it as the conclusion"},
       {"kind": "absent", "type": "None when the Fact has no predicate/value", "handled_at": "src/cortex/validation/abduction.py:judge rejects with a reason and no engine call"},
       {"kind": "raises", "type": "cannot raise: it delegates to the engine's own atom resolution and ground_atom's guard", "handled_at": "src/cortex/validation/logic_engine.py:fact_atom"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "abduction.AbductionGate.judge",
     "callee": "logic_engine.ground_atom",
     "exits": [
       {"kind": "returns", "type": "str — hypothesis('user', <slug>)", "handled_at": "src/cortex/validation/abduction.py:judge puts it in the with-hypothesis chain"},
       {"kind": "absent", "type": "cannot be absent: judge rejects an unusable slug before building the atom", "handled_at": "src/cortex/validation/abduction.py:judge rejects an empty slug with a reason, then calls ground_atom"},
       {"kind": "raises", "type": "ValueError for an unsafe predicate or no argument", "handled_at": "src/cortex/validation/abduction.py:judge rejects the hypothesis with the ValueError as the reason"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "abduction.AbductionGate.judge",
     "callee": "validation.ConceptValidationService.load_facts",
     "exits": [
       {"kind": "returns", "type": "None; the engine now holds the background minus the observation", "handled_at": "src/cortex/validation/abduction.py:judge then runs the two validations"},
       {"kind": "absent", "type": "an empty background is a legal call: the engine holds no axiom", "handled_at": "src/cortex/validation/abduction.py:judge passes [] and the with-hypothesis call must still derive the observation"},
       {"kind": "raises", "type": "cannot raise: it filters inactive facts and skips those with no atom", "handled_at": "src/cortex/validation/logic_engine.py:LogicEngine.load_facts"},
       {"kind": "effect", "type": "replaces the engine's axioms (one global engine per gate)"}
     ]},
    {"site": "abduction.AbductionGate.judge",
     "callee": "validation.ConceptValidationService.validate",
     "exits": [
       {"kind": "returns", "type": "ValidationResult — valid and a suggested_fix, or invalid with a reason", "handled_at": "src/cortex/validation/abduction.py:judge turns the two results into a HypothesisVerdict"},
       {"kind": "absent", "type": "cannot be absent: it always answers, invalid included", "handled_at": "src/cortex/validation/logic_engine.py:LogicEngine.validate_derivation"},
       {"kind": "raises", "type": "cannot raise: the engine catches its own parser, pyDatalog and Exception", "handled_at": "src/cortex/validation/logic_engine.py:LogicEngine.validate_derivation"},
       {"kind": "effect", "type": "process-global pyDatalog is cleared and reloaded (guarded by the engine lock)"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "callee": "memory.FactRepository.get_by_symbolic_repr",
     "exits": [
       {"kind": "returns", "type": "the active belief with that slug", "handled_at": "src/cortex/validation/abduction.py:abduce skips the hypothesis, so a second pass records no evidence"},
       {"kind": "absent", "type": "None — no fact with the slug", "handled_at": "src/cortex/validation/abduction.py:abduce proceeds to the write"},
       {"kind": "raises", "type": "database exceptions", "handled_at": "src/cortex/validation/abduction.py:abduce propagates to _abduction_loop's except block, which logs and retries next interval"},
       {"kind": "effect", "type": "one SELECT per accepted candidate"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "callee": "memory.FactStore.add_fact",
     "exits": [
       {"kind": "returns", "type": "Fact — the stored belief, with the evidence engine's confidence", "handled_at": "src/cortex/validation/abduction.py:abduce uses its id for the Concept and the event, and appends it to the answer"},
       {"kind": "absent", "type": "cannot be absent: a new belief is always stored, an existing slug is skipped before the call", "handled_at": "src/cortex/validation/abduction.py:abduce"},
       {"kind": "raises", "type": "database exceptions", "handled_at": "src/cortex/validation/abduction.py:abduce propagates to the loop, which logs and retries; the candidate is not announced"},
       {"kind": "effect", "type": "one INSERT (or the evidence-engine upsert) and one evidence row, source 'llm'"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "callee": "memory.ConceptRepository.store",
     "exits": [
       {"kind": "returns", "type": "Concept", "handled_at": "src/cortex/validation/abduction.py:abduce uses its id for the event payload"},
       {"kind": "absent", "type": "cannot be absent: one explanation per stored belief", "handled_at": "src/cortex/validation/abduction.py:abduce"},
       {"kind": "raises", "type": "database exceptions", "handled_at": "src/cortex/validation/abduction.py:abduce propagates to the loop; the belief stays and is self-justifying through payload.explains, and no event claims an explanation that was not stored"},
       {"kind": "effect", "type": "one INSERT into concepts"}
     ]},
    {"site": "abduction.AbductionService.abduce",
     "callee": "events.EventEmitter.emit",
     "exits": [
       {"kind": "returns", "type": "None", "handled_at": "src/cortex/validation/abduction.py:abduce returns the stored beliefs"},
       {"kind": "absent", "type": "not called when no emitter is injected", "handled_at": "src/cortex/validation/abduction.py:abduce skips the announcement; the write is unaffected"},
       {"kind": "raises", "type": "nothing: EventEmitter.emit swallows and logs a bus failure", "handled_at": "src/cortex/events/emitter.py:emit"},
       {"kind": "effect", "type": "publishes concept.abduced with salience 0.6"}
     ]}
  ]
}
```
