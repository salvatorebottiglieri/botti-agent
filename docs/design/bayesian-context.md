# Program design: Bayesian context inference (#121)

Spec: `docs/specs/bayesian-context.md`. Decision: `docs/adr/0026-bayesian-context-inference.md`.
Tickets: #206 (kernel), #207 (CPT table + fallback), #208 (evidence), #209 (service +
labelled periods), #210 (Fact, event, bundle).

The shape in one paragraph: `ContextProvider.get_memory_context()` gains a fifth dimension
that calls `ContextInferenceService.infer()`. `infer` reads the latest `LOCATION` /
`ACTIVITY` / `CALENDAR` facts, turns them plus the clock into an `EvidenceBundle`, resolves
the network's cells (learned when `samples_seen >= SAMPLE_THRESHOLD`, the hand-written prior
below it), runs variable elimination for `P(user_state | evidence)`, increments the counts of
the observed learnable cells, upserts one `FactType.CONTEXT` fact and emits
`context.inferred`. Everything numeric lives in `cortex/memory/inference/`; the rest of the
system sees one field on the bundle and one line in the prompt.

## The network

Six discrete nodes, 480 cells in the joint, seven edges.

```
part_of_day ──┬──► location ──► activity
day_type ─────┘       │
                      ├──► user_state ◄── calendar
part_of_day ──────────┘
```

| Node | Values | Parents | Learned? |
|---|---|---|---|
| `part_of_day` | day, night | — | no (always observed from the clock) |
| `day_type` | weekday, weekend | — | no (always observed from the clock) |
| `calendar` | free, meeting | — | no (always observed: `free` when no calendar fact is in the window) |
| `location` | home, work, outside | part_of_day, day_type | **yes** — 4 cells |
| `activity` | idle, focused, active, leisure | location, part_of_day | **yes** — 6 cells |
| `user_state` | working, commuting, resting, socialising, sleeping | location, part_of_day, calendar | no — 12 cells, hand-written |

`LEARNABLE_NODES = ("location", "activity")` is the invariant, not a comment: a cell is
learned only when the child **and every parent** is observed, which is why `user_state` never
appears in `bn_cpts` — `activity` is latent and nothing labels the state. The two directions
earn their place differently: the diagnostic table (12 rows) is the designer's claim about
what a place and a time mean, and the generative cells inform a *missing* observation — with
no activity fact, the observed place raises `P(focused)`, which raises `P(working)` when the
place itself is missing too.

The 12 hand-written `user_state` rows, in `(location, part_of_day, calendar)` order and
`(working, commuting, resting, socialising, sleeping)` order, are in `structure.py`. The two
labelled periods the spec requires are rows of that table:

- `("home", "night", "free")` → resting 0.22, **sleeping 0.70**
- `("work", "day", "meeting")` → **working 0.90**, commuting 0.02, resting 0.04,
  socialising 0.04, sleeping 0.00

Because `location`, `part_of_day` and `calendar` are all observed in those periods, the
posterior is the cell itself — which is exactly what makes the two periods a test of the
**table**, not of the elimination. The elimination is tested separately, against a brute-force
enumeration of the joint.

## Cells, priors and the fallback

A cell is keyed `(node, parent_state)` where `parent_state` is the parents' values joined by
`|` in the structure's declared order (`"day|weekday"`), and `""` for a root.

`resolve_cells(nodes, rows, *, threshold)` returns the effective table:

```
effective(node, parent_state) = counts / sum(counts)   if sum(counts) >= threshold
                                cell_prior(node, parent_state)   otherwise
```

No interpolation and no smoothing: below the threshold a stored row is invisible, which is
what makes "sparse data cannot produce a confidently-wrong posterior" a statement a test can
assert with `==` instead of a tolerance. The accepted cost — a discontinuity when a cell
crosses the threshold — is in ADR-0026 § Consequences.

## Decisions

## Decision — the numeric kernel is NumPy, `pgmpy` is not added

**Choice.** ~150 lines of NumPy in `network.py` (factors, broadcast-multiply, bucket
elimination), with the correctness proved by a test that compares it to a brute-force
enumeration of the joint.

**Rejected.** `pgmpy`: nine nodes and 480 cells do not justify `scipy` + `pandas` +
`networkx` + `torch` + `statsmodels` + `joblib` in the install graph, and Cortex's dependency
posture is deliberately lean. Also rejected: enumerating the joint in production — it works
at six nodes and becomes exponential at the seventh.

**Consequences.** We own the kernel's correctness, so the elimination is pinned against an
independent oracle in `tests/memory/inference/test_network.py`. No install change.

**Sign-off.** The owner approved the phase plan that puts this decision in the ADR:
`docs/specs/bayesian-context.md` § Phase plan, 2026-12-09 — *"Approved: 2026-12-09, owner in
chat — 'voglio che tu faccia da orchestratore automatico dove possibile ... le issue
attualmente aperte fino a esaurirle' and 'ogni agente deve usare il workflow ovviamente'"* —
and § Premises P1/P2 record that *"the ADR decides"* where the issue's premises were
falsified.

## Decision — `FactType.CONTEXT` is added; the posterior is not a `CONCEPT` or a `CUSTOM`

**Choice.** One additive member on `FactType` (`CONTEXT = "context"`), with the payload
contract `{"state", "distribution", "evidence", "samples"}`.

**Rejected.** `CONCEPT` — that word already means the Datalog-validated derived abstraction
with a `proof_chain` and a `validated` flag (ADR-0007); a distribution is not a proof.
`CUSTOM` — the absence of a decision: nothing could query the posterior and the memory
context could not filter it. A new table — that is the parallel store the issue forbids.

**Consequences.** No data migration (`facts.type` is `VARCHAR(50)` with no `CHECK`), a new
vocabulary entry in `CONTEXT.md`, and an older reader that meets a type it does not know
rather than a type it misreads.

**Sign-off.** Same approval, and `docs/specs/bayesian-context.md` § Premises P2 is the
premise that forced it: *"either the enum gains `CONTEXT` (a documented contract change) or
the posterior rides another type; the ADR decides"*. The ADR decided, in Decision 3; this
design records the consequences before the code.

## Decision — `FactStore.store_inferred` is the only bypass of the evidence engine's ownership of confidence

**Choice.** `FactStore` gains one narrow method beside `add_fact`: it upserts a derived
posterior and writes `confidence` as given, and it **refuses every fact whose type is not
`CONTEXT`**.

**Rejected.** Routing the posterior through `add_fact` — `update_rule` would map
`P(sleeping)=0.9` to `0.71` and destroy the calibration the feature exists to provide.
Writing `facts.confidence` from the inference package directly — that bypasses both the
store and its type guard, and the next caller would copy it.

**Consequences.** Two writers of `facts.confidence` exist, separated by type and by a
refusal that is a test: the evidence engine owns every fact but `CONTEXT`, and
`store_inferred` owns `CONTEXT` alone. `add_fact` is untouched.

**Sign-off.** Same approval; the constraint comes from the spec's non-negotiable that *"the
posterior is a Fact with confidence, not a parallel store"*, which cannot be satisfied by
either of the rejected options.

## Decision — the package lives inside `cortex.memory`, not in `cortex.learning`

**Choice.** `cortex/memory/inference/`, one new protected sub-package of Memory, published
through the Memory door.

**Rejected.** `cortex.learning.bayes` (the research doc's tentative layout): `learning`
already imports `memory` (`learning/patterns/projection.py`), so a `memory → learning` edge
is a sibling cycle `lint-imports` refuses. A new top-level module: a `layers` entry, an
`acyclic_siblings` ancestor, a protected contract and a `forbidden` list entry, for 150 lines
only Memory calls.

**Consequences.** `pyproject.toml` gains one line (`cortex.memory.inference` in the existing
memory contract) and no other contract changes. `tests/unit/test_module_boundaries.py` reads
the contracts off disk, so it must stay green with that one line.

**Sign-off.** Same approval; ADR-0026 § Decision 2 records the reasoning.

```json design
{
  "feature": "bayesian-context",
  "call_stack": {
    "name": "ContextProvider.get_memory_context",
    "children": [
      {"name": "ContextProvider.get_inferred_context", "note": "the fifth dimension, degraded like the other four",
       "children": [
         {"name": "ContextInferenceService.infer", "note": "the only orchestration",
          "children": [
            {"name": "FactRepository.get_by_type", "note": "LOCATION, ACTIVITY, CALENDAR — one per type, latest first"},
            {"name": "build_evidence", "note": "facts + clock -> observed node states"},
            {"name": "PostgresCPTStore.load", "note": "the learnable cells"},
            {"name": "resolve_cells", "note": "learned above the threshold, prior below",
             "children": [
               {"name": "cell_prior", "note": "the hand-written cell; KeyError when missing"}
             ]},
            {"name": "DiscreteBayesNet.posterior", "note": "variable elimination",
             "children": []},
            {"name": "PostgresCPTStore.observe", "note": "online Dirichlet increment, observed learnable cells only",
             "children": []},
            {"name": "parent_state_of", "note": "the cell key from the evidence, used as the samples key and the observe argument"},
            {"name": "FactStore.store_inferred", "note": "the Fact, confidence = max(distribution)"},
            {"name": "EventEmitter.emit", "note": "context.inferred, salience 0.3"}
          ]}
       ]}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "src/cortex/memory/inference/__init__.py", "note": "the sub-package door: ContextInferenceService, ContextPosterior, render_context"},
    {"kind": "add", "path": "src/cortex/memory/inference/models.py", "note": "NodeSpec, CPTRow, EvidenceBundle, ContextPosterior, ContextState"},
    {"kind": "add", "path": "src/cortex/memory/inference/constants.py", "note": "SAMPLE_THRESHOLD, CONTEXT_SALIENCE, MEETING_WINDOW — the inference's calibration; clock bounds live in evidence.py, read widths in service.py"},
    {"kind": "add", "path": "src/cortex/memory/inference/structure.py", "note": "the hand-crafted DAG as data: nodes, prior cells, LATENT_PRIOR, LEARNABLE_NODES"},
    {"kind": "add", "path": "src/cortex/memory/inference/network.py", "note": "factors, resolve_cells, variable elimination"},
    {"kind": "add", "path": "src/cortex/memory/inference/evidence.py", "note": "facts + clock -> EvidenceBundle; the keyword tables"},
    {"kind": "add", "path": "src/cortex/memory/inference/store.py", "note": "CPTStore protocol and PostgresCPTStore"},
    {"kind": "add", "path": "src/cortex/memory/inference/service.py", "note": "ContextInferenceService"},
    {"kind": "add", "path": "src/cortex/memory/inference/render.py", "note": "the one prompt line"},
    {"kind": "add", "path": "migrations/012_bn_cpts.sql", "note": "the CPT table"},
    {"kind": "mod", "path": "src/cortex/memory/models.py", "note": "FactType.CONTEXT"},
    {"kind": "mod", "path": "src/cortex/memory/fact_store.py", "note": "store_inferred"},
    {"kind": "mod", "path": "src/cortex/memory/context_provider.py", "note": "the fifth dimension"},
    {"kind": "mod", "path": "src/cortex/memory/__init__.py", "note": "the door publishes render_context"},
    {"kind": "mod", "path": "src/cortex/shared/bundle.py", "note": "MemoryContext.context (TYPE_CHECKING annotation)"},
    {"kind": "mod", "path": "src/cortex/events/types.py", "note": "EventTypes.CONTEXT_INFERRED"},
    {"kind": "mod", "path": "src/cortex/agentic/reasoner.py", "note": "one system message from render_context"},
    {"kind": "mod", "path": "src/cortex/main.py", "note": "constructs PostgresCPTStore and the service"},
    {"kind": "mod", "path": "pyproject.toml", "note": "cortex.memory.inference joins the memory contract"},
    {"kind": "mod", "path": "CONTEXT.md", "note": "the vocabulary: latent context, CPT, prior fallback"},
    {"kind": "add", "path": "docs/models/bayesian-context.md", "note": "the as-built model, with the CPT row statechart"},
    {"kind": "add", "path": "tests/memory/inference/__init__.py", "note": "test package"},
    {"kind": "add", "path": "tests/memory/inference/test_structure.py", "note": "closure and normalisation of every cell"},
    {"kind": "add", "path": "tests/memory/inference/test_network.py", "note": "VE equals a brute-force enumeration"},
    {"kind": "add", "path": "tests/memory/inference/test_fallback.py", "note": "19 samples invisible, 20 samples visible"},
    {"kind": "add", "path": "tests/memory/inference/test_store.py", "note": "no latent cell, ever"},
    {"kind": "add", "path": "tests/memory/inference/test_evidence.py", "note": "the pure mapping, every keyword"},
    {"kind": "add", "path": "tests/memory/inference/test_service.py", "note": "one Fact per inference, the online update"},
    {"kind": "add", "path": "tests/memory/inference/test_render.py", "note": "one prompt line, or none"},
    {"kind": "add", "path": "tests/unit/agentic/test_reasoner_context_prompt.py", "note": "the posterior reaches the prompt as one system message"},
    {"kind": "add", "path": "tests/memory/inference/test_labelled_periods.py", "note": "sleep and the calendar meeting, end to end"}
  ],
  "signatures": [
    {"module": "src/cortex/memory/inference/models.py", "language": "python",
     "code": "class ContextState(StrEnum):\n    WORKING = \"working\"\n    COMMUTING = \"commuting\"\n    RESTING = \"resting\"\n    SOCIALISING = \"socialising\"\n    SLEEPING = \"sleeping\"\n\n\n@dataclass(frozen=True)\nclass NodeSpec:\n    name: str\n    values: tuple[str, ...]\n    parents: tuple[str, ...] = ()\n\n\n@dataclass(frozen=True)\nclass CPTRow:\n    counts: dict[str, int]\n\n    @property\n    def samples_seen(self) -> int: ...\n\n\n@dataclass(frozen=True)\nclass EvidenceBundle:\n    values: dict[str, str] = field(default_factory=dict)\n\n\n@dataclass(frozen=True)\nclass ContextPosterior:\n    state: ContextState\n    distribution: dict[ContextState, float]\n    evidence: dict[str, str] = field(default_factory=dict)\n    samples: dict[str, int] = field(default_factory=dict)\n\n    @property\n    def confidence(self) -> float: ...\n\n    def to_payload(self) -> dict[str, Any]: ..."},
    {"module": "src/cortex/memory/inference/structure.py", "language": "python",
     "code": "def cell_prior(node: str, parent_state: str) -> tuple[float, ...]: ...\n\ndef parent_state_of(node: str, evidence: Mapping[str, str]) -> str: ..."},
    {"module": "src/cortex/memory/inference/network.py", "language": "python",
     "code": "def resolve_cells(\n    nodes: Mapping[str, NodeSpec],\n    rows: Mapping[CellKey, CPTRow],\n    *,\n    threshold: int,\n) -> dict[CellKey, np.ndarray]: ...\n\n\nclass DiscreteBayesNet:\n    def __init__(self, nodes: Mapping[str, NodeSpec], cells: Mapping[CellKey, np.ndarray]) -> None: ...\n\n    def posterior(self, query: str, evidence: Mapping[str, str]) -> dict[str, float]: ..."},
    {"module": "src/cortex/memory/inference/evidence.py", "language": "python",
     "code": "def build_evidence(facts: Sequence[Fact], *, now: datetime) -> EvidenceBundle: ..."},
    {"module": "src/cortex/memory/inference/store.py", "language": "python",
     "code": "class CPTStore(Protocol):\n    async def load(self) -> dict[CellKey, CPTRow]: ...\n\n    async def observe(self, node: str, parent_state: str, child: str) -> None: ...\n\n\nclass PostgresCPTStore:\n    def __init__(\n        self, session_factory: Callable[[], AbstractAsyncContextManager[Any]] = DbSession\n    ) -> None: ...\n\n    async def load(self) -> dict[CellKey, CPTRow]: ...\n\n    async def observe(self, node: str, parent_state: str, child: str) -> None: ..."},
    {"module": "src/cortex/memory/inference/service.py", "language": "python",
     "code": "class ContextInferenceService:\n    def __init__(\n        self,\n        fact_repository: FactRepository,\n        cpt_store: CPTStore,\n        *,\n        fact_store: FactStore | None = None,\n        emitter: EventEmitter | None = None,\n    ) -> None: ...\n\n    async def infer(self, *, now: datetime | None = None) -> ContextPosterior: ..."},
    {"module": "src/cortex/memory/inference/render.py", "language": "python",
     "code": "def render_context(posterior: ContextPosterior | None) -> str | None: ..."},
    {"module": "src/cortex/memory/interfaces.py", "language": "python",
     "code": "class FactRepository(ABC):\n    @abstractmethod\n    async def get_by_type(\n        self,\n        fact_type: FactType,\n        *,\n        limit: int = 50,\n        active_only: bool = True,\n    ) -> list[Fact]: ..."},
    {"module": "src/cortex/memory/fact_store.py", "language": "python",
     "code": "class FactStore:\n    async def store_inferred(self, fact: Fact) -> Fact: ..."},
    {"module": "src/cortex/memory/context_provider.py", "language": "python",
     "code": "class ContextProvider:\n    def __init__(\n        self,\n        fact_repository: FactRepository,\n        fact_store: FactStore,\n        concept_repository: ConceptRepository | None = None,\n        rule_service: RuleService | None = None,\n        concept_derivation_service: ConceptDerivationService | None = None,\n        llm_client: LLMClient | None = None,\n        context_inference: ContextInferenceService | None = None,\n    ): ...\n\n    async def get_memory_context(\n        self,\n        session_id: UUID | None,\n        query: str,\n        *,\n        max_facts: int = 10,\n        fact_types: list[FactType] | None = None,\n    ) -> MemoryContext: ...\n\n    async def get_inferred_context(self) -> ContextPosterior | None: ..."},
    {"module": "src/cortex/events/emitter.py", "language": "python",
     "code": "class EventEmitter:\n    async def emit(\n        self,\n        event_type: str,\n        payload: dict[str, Any] | None = None,\n        *,\n        session_id: UUID | None = None,\n        trace_id: str | None = None,\n        salience: float = 0.5,\n    ) -> None: ..."},
    {"module": "src/cortex/agentic/reasoner.py", "language": "python",
     "code": "class Reasoner:\n    def _build_prompt(self, context: Context) -> list[ChatMessage]: ..."}
  ],
  "data_flow": {
    "nodes": [
      {"id": "context_provider.ContextProvider.get_memory_context", "module": "src/cortex/memory/context_provider.py", "kind": "mod"},
      {"id": "context_provider.ContextProvider.get_inferred_context", "module": "src/cortex/memory/context_provider.py", "kind": "new"},
      {"id": "service.ContextInferenceService.infer", "module": "src/cortex/memory/inference/service.py", "kind": "new"},
      {"id": "evidence.build_evidence", "module": "src/cortex/memory/inference/evidence.py", "kind": "new"},
      {"id": "network.resolve_cells", "module": "src/cortex/memory/inference/network.py", "kind": "new"},
      {"id": "network.DiscreteBayesNet.posterior", "module": "src/cortex/memory/inference/network.py", "kind": "new"},
      {"id": "store.PostgresCPTStore.load", "module": "src/cortex/memory/inference/store.py", "kind": "new"},
      {"id": "store.PostgresCPTStore.observe", "module": "src/cortex/memory/inference/store.py", "kind": "new"},
      {"id": "structure.cell_prior", "module": "src/cortex/memory/inference/structure.py", "kind": "new"},
      {"id": "structure.parent_state_of", "module": "src/cortex/memory/inference/structure.py", "kind": "new"},
      {"id": "facts.FactRepository.get_by_type", "module": "src/cortex/memory/interfaces.py", "kind": "keep"},
      {"id": "fact_store.FactStore.store_inferred", "module": "src/cortex/memory/fact_store.py", "kind": "new"},
      {"id": "events.EventEmitter.emit", "module": "src/cortex/events/emitter.py", "kind": "keep"},
      {"id": "render.render_context", "module": "src/cortex/memory/inference/render.py", "kind": "new"},
      {"id": "reasoner.Reasoner._build_prompt", "module": "src/cortex/agentic/reasoner.py", "kind": "mod"}
    ],
    "edges": [
      {"from": "context_provider.ContextProvider.get_memory_context", "to": "context_provider.ContextProvider.get_inferred_context"},
      {"from": "context_provider.ContextProvider.get_inferred_context", "to": "service.ContextInferenceService.infer"},
      {"from": "service.ContextInferenceService.infer", "to": "facts.FactRepository.get_by_type"},
      {"from": "service.ContextInferenceService.infer", "to": "evidence.build_evidence"},
      {"from": "service.ContextInferenceService.infer", "to": "store.PostgresCPTStore.load"},
      {"from": "service.ContextInferenceService.infer", "to": "network.resolve_cells"},
      {"from": "service.ContextInferenceService.infer", "to": "network.DiscreteBayesNet.posterior"},
      {"from": "service.ContextInferenceService.infer", "to": "store.PostgresCPTStore.observe"},
      {"from": "service.ContextInferenceService.infer", "to": "fact_store.FactStore.store_inferred"},
      {"from": "service.ContextInferenceService.infer", "to": "events.EventEmitter.emit"},
      {"from": "network.resolve_cells", "to": "structure.cell_prior"},
      {"from": "service.ContextInferenceService.infer", "to": "structure.parent_state_of"},
      {"from": "reasoner.Reasoner._build_prompt", "to": "render.render_context"}
    ]
  },
  "contracts": [
    {"site": "context_provider.ContextProvider.get_memory_context",
     "callee": "context_provider.ContextProvider.get_inferred_context",
     "exits": [
       {"kind": "returns", "type": "ContextPosterior | None", "handled_at": "src/cortex/memory/context_provider.py:get_memory_context assigns it to MemoryContext.context"},
       {"kind": "absent", "type": "None when no service is injected", "handled_at": "src/cortex/memory/context_provider.py:get_inferred_context returns None; MemoryContext.context stays None and the prompt omits the line"},
       {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/memory/context_provider.py:get_memory_context catches it, logs, and appends 'context' to degraded_dimensions"},
       {"kind": "effect", "type": "may persist one Fact and emit context.inferred"}
     ]},
    {"site": "context_provider.ContextProvider.get_inferred_context",
     "callee": "service.ContextInferenceService.infer",
     "exits": [
       {"kind": "returns", "type": "ContextPosterior", "handled_at": "src/cortex/memory/context_provider.py:get_inferred_context returns it unchanged"},
       {"kind": "absent", "type": "cannot be absent", "handled_at": "infer always returns a distribution: with no evidence it returns the prior marginal, never None (invariant 2)"},
       {"kind": "raises", "type": "Exception (repository or CPT store failure)", "handled_at": "src/cortex/memory/context_provider.py:get_memory_context's except block degrades the 'context' dimension"},
       {"kind": "effect", "type": "writes one bn_cpts cell per observed learnable node, one Fact, one event"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "facts.FactRepository.get_by_type",
     "exits": [
       {"kind": "returns", "type": "list[Fact]", "handled_at": "src/cortex/memory/inference/service.py:infer concatenates the three lists and passes them to build_evidence"},
       {"kind": "absent", "type": "empty list", "handled_at": "src/cortex/memory/inference/service.py:infer passes what it has; build_evidence leaves that node unobserved"},
       {"kind": "raises", "type": "database exceptions", "handled_at": "propagates to ContextProvider.get_memory_context, which degrades the 'context' dimension and leaves the other four intact"},
       {"kind": "effect", "type": "three SELECTs (LOCATION, ACTIVITY, CALENDAR)"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "evidence.build_evidence",
     "exits": [
       {"kind": "returns", "type": "EvidenceBundle", "handled_at": "src/cortex/memory/inference/service.py:infer passes it to DiscreteBayesNet.posterior and to the online update"},
       {"kind": "absent", "type": "an empty bundle", "handled_at": "src/cortex/memory/inference/service.py:infer runs the net with no evidence; the posterior is the latent prior"},
       {"kind": "raises", "type": "ValueError", "handled_at": "cannot raise for unrecognised data (the mapping has a catch-all per node); a malformed value would propagate to the provider's except block"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "store.PostgresCPTStore.load",
     "exits": [
       {"kind": "returns", "type": "dict[CellKey, CPTRow]", "handled_at": "src/cortex/memory/inference/service.py:infer passes it to resolve_cells"},
       {"kind": "absent", "type": "an empty dict", "handled_at": "src/cortex/memory/inference/service.py:resolve_cells sees no row and every cell resolves to its prior"},
       {"kind": "raises", "type": "ValueError for a row naming a non-learnable node, database exceptions", "handled_at": "src/cortex/memory/inference/store.py:load raises; the provider's except block degrades 'context'"},
       {"kind": "effect", "type": "one SELECT"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "network.resolve_cells",
     "exits": [
       {"kind": "returns", "type": "dict[CellKey, np.ndarray]", "handled_at": "src/cortex/memory/inference/service.py:infer constructs DiscreteBayesNet with it"},
       {"kind": "absent", "type": "cannot be absent", "handled_at": "src/cortex/memory/inference/network.py:resolve_cells covers every cell of the structure, from the rows or from the priors"},
       {"kind": "raises", "type": "KeyError when the structure lacks a cell", "handled_at": "src/cortex/memory/inference/structure.py:cell_prior raises (invariant 9); propagates to the provider's except block"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "network.DiscreteBayesNet.posterior",
     "exits": [
       {"kind": "returns", "type": "dict[str, float] over the latent states, summing to 1", "handled_at": "src/cortex/memory/inference/service.py:infer turns it into a ContextPosterior (argmax + confidence)"},
       {"kind": "absent", "type": "cannot be absent", "handled_at": "src/cortex/memory/inference/network.py:posterior always returns the query's normalised distribution, evidence or not"},
       {"kind": "raises", "type": "ValueError for an unknown node or an out-of-domain evidence value", "handled_at": "src/cortex/memory/inference/network.py:posterior validates before the products; propagates to the provider's except block"},
       {"kind": "effect", "type": "pure (numpy only)"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "store.PostgresCPTStore.observe",
     "exits": [
       {"kind": "returns", "type": "None", "handled_at": "src/cortex/memory/inference/service.py:infer continues; the update is not part of the answer"},
       {"kind": "absent", "type": "not called for a node whose child or parent is unobserved", "handled_at": "src/cortex/memory/inference/service.py:infer filters on LEARNABLE_NODES and on the evidence covering the node and its parents (invariant 3)"},
       {"kind": "raises", "type": "ValueError for a non-learnable node, database exceptions", "handled_at": "src/cortex/memory/inference/store.py:observe refuses; the provider's except block degrades 'context'"},
       {"kind": "effect", "type": "one UPSERT on bn_cpts"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "fact_store.FactStore.store_inferred",
     "exits": [
       {"kind": "returns", "type": "Fact", "handled_at": "src/cortex/memory/inference/service.py:infer discards it — the returned ContextPosterior is the answer"},
       {"kind": "absent", "type": "not called when no FactStore is injected", "handled_at": "src/cortex/memory/inference/service.py:infer skips the write; the posterior is still returned"},
       {"kind": "raises", "type": "ValueError for a non-CONTEXT fact, database exceptions", "handled_at": "src/cortex/memory/fact_store.py:store_inferred refuses (invariant 5); the provider's except block degrades 'context'"},
       {"kind": "effect", "type": "one INSERT or UPDATE of the context.inferred fact"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "events.EventEmitter.emit",
     "exits": [
       {"kind": "returns", "type": "None", "handled_at": "src/cortex/memory/inference/service.py:infer returns the posterior after the write"},
       {"kind": "absent", "type": "not called when no emitter is injected", "handled_at": "src/cortex/memory/inference/service.py:infer skips the announcement; the posterior is unaffected"},
       {"kind": "raises", "type": "nothing: EventEmitter.emit swallows and logs a publish failure", "handled_at": "src/cortex/events/emitter.py:emit catches the bus exception, so a dead bus costs a log line, not the inference"},
       {"kind": "effect", "type": "publishes context.inferred with salience 0.3"}
     ]},
    {"site": "network.resolve_cells",
     "callee": "structure.cell_prior",
     "exits": [
       {"kind": "returns", "type": "tuple[float, ...]", "handled_at": "src/cortex/memory/inference/network.py:resolve_cells converts it to np.ndarray and normalises the sum check"},
       {"kind": "absent", "type": "cannot be absent", "handled_at": "every cell is a tuple of floats; a missing cell is the raises exit, not an empty answer"},
       {"kind": "raises", "type": "KeyError", "handled_at": "not caught: a structure with a hole must fail loudly, and the provider's except block degrades 'context' (invariant 9)"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "service.ContextInferenceService.infer",
     "callee": "structure.parent_state_of",
     "exits": [
       {"kind": "returns", "type": "str", "handled_at": "src/cortex/memory/inference/service.py:infer uses it as the key of `samples` and as the `parent_state` argument to PostgresCPTStore.observe"},
       {"kind": "absent", "type": "cannot be absent", "handled_at": "the empty string is the root key, so a node with no parent still has a key"},
       {"kind": "raises", "type": "KeyError when a parent is missing from the evidence", "handled_at": "unreachable from infer: the iteration filters on `all(parent in bundle.values for parent in NODES[node].parents)` before parent_state_of is called, so every parent is observed and no handler is written"},
       {"kind": "effect", "type": "pure"}
     ]},
    {"site": "reasoner.Reasoner._build_prompt",
     "callee": "render.render_context",
     "exits": [
       {"kind": "returns", "type": "str", "handled_at": "src/cortex/agentic/reasoner.py:_build_prompt appends one system message 'Inferred state: ...'"},
       {"kind": "absent", "type": "None when the posterior is None", "handled_at": "src/cortex/agentic/reasoner.py:_build_prompt appends no message"},
       {"kind": "raises", "type": "cannot raise", "handled_at": "src/cortex/memory/inference/render.py:render_context only formats floats already validated by ContextPosterior"},
       {"kind": "effect", "type": "pure"}
     ]}
  ]
}
```

## Test plan

Per ticket, red first:

- **#206** — `test_network.py`: VE against a brute-force joint enumeration over every
  combination of two observed nodes plus none; a query that is not observed; an observed
  query (degenerate). `test_structure.py`: for every node and every parent-state tuple, the
  cell exists, has one entry per value, and sums to 1.
- **#207** — `test_fallback.py`: a row with 19 counts is *equal* (`==`) to no row at all; at
  20 it moves; a row of all-zeros does not divide by zero. `test_store.py`: `observe` refuses
  every node outside `LEARNABLE_NODES`, enumerated from the structure, and `load` refuses a
  row it did not write.
- **#208** — `test_evidence.py`: each keyword set, the catch-all, the missing fact, the
  calendar window's two edges, the unparseable `start_time`, and order-independence.
- **#209** — `test_service.py`: the online update touches only observed learnable cells and
  only when the parents are observed; `test_labelled_periods.py`: the two periods.
- **#210** — `test_service.py`: two inferences leave one fact whose confidence is the
  distribution's max; `test_fact_store.py`: `store_inferred` refuses a `LOCATION` fact;
  `test_context_provider.py`: the degrading fifth dimension.

The mutation manifest for the prover targets the nine laws of the spec plus the two labelled
periods; each mutant is one line of `network.py`, `store.py`, `evidence.py` or `service.py`.

## External fixtures

None. Every test builds facts in memory; no test reads a captured response, a vendor schema
or a file produced by another tool.
