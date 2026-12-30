# Architecture

> **Current truth** for Cortex's module layout, event bus, persistence and deployment.
> Updated in place. Decisions (and the alternatives rejected) live in `docs/adr/`.
> Subsystems with their own spec: [agentic-loop.md](agentic-loop.md),
> [evidence-system.md](evidence-system.md), [minion-protocol.md](minion-protocol.md),
> [eval-system.md](eval-system.md), [trace-system.md](trace-system.md),
> [rule-system.md](rule-system.md), [safety-net.md](safety-net.md),
> [datalog-detectors.md](datalog-detectors.md).

## Sources of truth

- `CONTEXT.md` — vocabulary.
- `docs/adr/` — why (decisions, rejected alternatives).
- GitHub issues — planned work, with acceptance criteria.
- This document — the system as a whole. **Keep it in sync with changes.**

## System overview

One diagram, all subsystems. Nodes are grouped by the enforced order (see the
module map below); external systems and data stores are outside the `Cortex`
groups.
Solid arrows are runtime calls; `-.` arrows are protocol/MQTT paths.

```mermaid
flowchart TB
    subgraph Actors
        User([User])
        Admin([Admin / CLI])
        Edge([Minions<br/>phone / card / laptop])
    end

    subgraph External
        LLMProvider[[LLM provider<br/>OpenAI-compatible]]
        Sidecar[[rizzo-pii<br/>pseudonymizer]]
    end

    subgraph G1["G1 integration"]
        Protocol[cortex_protocol]
        Laptop[laptop-minion]
        Root[main.py<br/>composition root]
    end

    subgraph G2["G2 orchestration"]
        API[api routes]
        Execution[ExecutionModule]
        Interaction[InteractionService]
    end

    subgraph G3["G3 consumers"]
        Eval[eval]
        Obs[observability]
        Trace[trace]
    end

    subgraph G4["G4 agentic core"]
        Loop[AgentLoop]
        CtxBuilder[ContextBuilder]
        Reasoner[Reasoner]
        LoopExec[LoopExecutor]
    end

    subgraph G5["G5 services"]
        ToolSvc[ToolExecutorService]
        MinionSvc[MinionService]
    end

    subgraph G6["G6 host access"]
        HostAccess[cortex.hostaccess<br/>policy / service / server]
    end

    subgraph G7["G7 modules"]
        Sessions[sessions]
        Memory[memory<br/>FactStore / EvidenceStore / ContextProvider / FactExtractor]
        Validation[validation<br/>LogicEngine / ConceptValidation / Derivation]
        Goals[goals]
        MinionsMod[minions gateway]
        Learning[learning<br/>ESN reservoir / pattern detectors]
        Rules[rules<br/>RuleService]
        Notifications[notifications<br/>push subscriptions / publisher]
    end

    subgraph G8["G8 primitives"]
        River[(events - The River)]
        LLM[llm]
        Tools[tools]
        DB[db]
    end

    subgraph G9["G9 foundation"]
        Config[config]
        Logging[logging]
        Safety[safety<br/>backup / journal / shell guard]
    end

    subgraph G10["G10 shared"]
        Shared[shared<br/>bundle / loop events]
    end

    PG[(Postgres)]
    MQ{{Mosquitto MQTT}}

    User --> API
    Admin --> API
    Edge -. MQTT .-> MQ
    Laptop --> MQ
    MQ --> MinionSvc

    API --> Execution
    API --> Interaction
    API --> MinionSvc
    API --> Obs
    API --> Sessions
    API --> Shared
    Execution --> Loop
    Execution --> Obs
    Execution --> Sessions
    Interaction --> Sessions

    Eval --> Loop
    Eval --> Rules
    Eval --> Shared
    Obs --> DB
    Obs --> Shared
    Trace --> DB
    Trace --> Sidecar
    Trace --> Shared

    Loop --> CtxBuilder
    Loop --> Reasoner
    Loop --> LoopExec
    Loop --> River
    Loop --> Shared
    CtxBuilder --> Memory
    CtxBuilder --> Sessions
    CtxBuilder --> Tools
    Reasoner --> LLM
    LLM --> LLMProvider
    LoopExec --> ToolSvc
    ToolSvc --> Tools
    ToolSvc --> River

    MinionSvc --> Memory
    MinionSvc --> River
    Learning --> River
    Learning --> Memory
    Learning --> Validation
    Laptop --> Protocol

    Memory --> Shared
    Memory --> Rules
    Memory --> DB
    Validation --> Memory
    Rules --> DB
    Sessions --> DB
    Goals --> DB
    MinionsMod --> River
    HostAccess --> Tools
    HostAccess --> Shared
    DB --> Safety
    DB --> PG
```

> The minion path drawn as `Edge -. MQTT .-> MQ` is **not wired end to end
> today** — see [minion-protocol.md](minion-protocol.md) § Status.
> `cortex_protocol` is the shared schema package that `laptop-minion` (and
> future phone/card minions) depend on.

Runtime at a glance — one chat turn (details in
[agentic-loop.md](agentic-loop.md), trace wrapping in
[trace-system.md](trace-system.md)):

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant API as API route
    participant EX as ExecutionModule
    participant L as AgentLoop
    participant CB as ContextBuilder
    participant R as Reasoner
    participant LX as LoopExecutor

    C->>API: POST /chat/stream
    API->>EX: stream_chat(session, message, trace_enabled)
    EX->>L: stream_chat(...)
    loop until RESPOND (max 20 iterations)
        L->>CB: build(session, message, CHAT)
        CB-->>L: Context: history + facts + tools + ambient
        L->>R: reason(context)
        R-->>L: Decision
        alt EXECUTE_TOOLS
            L->>LX: execute_single(tool_call)
            LX-->>L: ToolResult
        else RESPOND
            L-->>EX: text + done
        end
    end
    EX-->>API: LoopEvents (TraceRecorder wraps the stream if enabled)
    API-->>C: SSE frames
```

Modules communicate by publishing and subscribing to events, not by calling each
other directly. Direct calls exist only where the composition root wires a
consumer to a producer (services, repositories).

## The River (event bus)

`src/cortex/events/`:

| Piece | Role |
|---|---|
| `EventBus` (`bus.py`) | In-memory asyncio pub/sub. Wildcard `"*"` subscriptions, per-handler error isolation, `start()`/`stop()` lifecycle. |
| `BaseEvent` / `EventMetadata` (`base.py`) | Every event carries `type`, `payload`, and metadata: `timestamp`, `source_module`, `trace_id`, `session_id`, `salience` ∈ [0,1], `correlation_id`. |
| `EventEmitter` (`emitter.py`) | Safe publish seam: never raises, tolerates a `None` bus. Every module publishes through this. |
| `EventTypes` (`types.py`) | The canonical event-name enum. |

Event types (`EventTypes`):

| Group | Names |
|---|---|
| Conversation | `user.message`, `conversation.message`, `conversation.ended` |
| Sensor | `location`, `payment`, `activity`, `calendar`, `call_log`, `app_usage` |
| Learning | `pattern.detected`, `preference.learned`, `recommendation.generated`, `recommendation.executed` |
| Tools / goals | `tool.request`, `tool.result`, `goal.created`, `goal.status`, `goal.completed`, `goal.failed`, `goal.resumed` |
| Validation | `concept.validated`, `concept.rejected` |
| Rules | `rule.promoted` (published after the rule's commit; the line the next chat turn opens with, #173) |
| Lifecycle | `module.spawn`, `module.terminate` |
| Wildcard | `*` |

> `LoopEvent` (the agent loop's progress stream) is **not** a bus event — see
> [agentic-loop.md](agentic-loop.md).

## Module map

### The enforced order

The order below is not a convention: `[tool.importlinter]` in `pyproject.toml`
holds it (ADR-0022). A module may import a group **below** it; a same-group
import is legal only if it closes no cycle (`acyclic_siblings`). Top to bottom
in the table, bottom-up in the sections that follow it:

| # | Group | Members |
|---|---|---|
| 1 | integration | `main`, `cli` |
| 2 | orchestration | `api`, `execution`, `interaction` |
| 3 | consumers | `eval`, `observability`, `trace` |
| 4 | agentic core | `agentic` |
| 5 | services | `services` |
| 6 | host access | `hostaccess` |
| 7 | modules | `sessions`, `memory`, `validation`, `goals`, `minions`, `rules`, `learning`, `notifications` |
| 8 | primitives | `events`, `llm`, `tools`, `db` |
| 9 | foundation | `config`, `logging`, `safety` |
| 10 | shared | `shared` |

The scale follows **who drives whom**, not the folder names. The one place
where this inverts the older L0–L6 numbering this document used is `eval` and
`trace`: the old table filed both under Layer 2 (standalone modules) while
`agentic` was Layer 4, and the check puts them *above* it. They belong above
because they consume the loop — the eval harness builds a real `AgentLoop`
(`eval/runner.py`) and the trace recorder consumes the `LoopEvent` stream it
emits — and a consumer below what it drives would have to be imported by it.
The diagram at the top already drew `Eval --> Loop`; the numbers said the
inverse.

### Group 10 — shared

| Piece | Path | Role |
|---|---|---|
| The bundle | `src/cortex/shared/bundle.py` | `MemoryContext` (facts, personality, ambient, rules, `context`, `degraded_dimensions`), `PersonalityContext`, `AmbientContext` — what the Memory Module contributes to a reasoning step |
| The loop's events | `src/cortex/shared/loop_events.py` | `LoopEvent` and its eight subclasses (`thinking`, `text`, `tool_start`, `tool_done`, `done`, `ask_user`, `consent_requested`, `error`); `event_type` is the wire name, `to_dict()` the JSON form |
| The access wire | `src/cortex/shared/access.py` | `AccessRequest` / `AccessResponse` / `AccessStatus`, the consent vocabulary and `CONSENT_CONTROL` — the envelope the container's executor and the host sidecar both speak (#120, ADR-0027); it carries no path, no policy and no secret |

`shared` imports nothing from `cortex` at runtime: its only `cortex` imports
are `Fact`, `Rule`, `UsageStats` and `ContextPosterior` under `if TYPE_CHECKING:`. A type it needs
at runtime would have to move down with it.

### Group 9 — foundation

| Component | Path | Role |
|---|---|---|
| Config | `src/cortex/config/` | YAML + env settings (Pydantic); per-module settings models |
| Logging | `src/cortex/logging/` | structlog setup, `trace_id` propagation |
| Safety | `src/cortex/safety/` | `backup.py` (PostgreSQL dumps, the external store), `journal.py` (snapshots, journal, undo), `shell_guard.py` (deny-list). See [safety-net.md](safety-net.md), ADR-0021 |

### Group 8 — primitives

| Component | Path | Role |
|---|---|---|
| Event bus | `src/cortex/events/` | The River (above) |
| LLM | `src/cortex/llm/` | Provider-agnostic `LLMClient`; `LLMClientFactory`; `CircuitBreaker` wrapper (ADR-0009) |
| Tools | `src/cortex/tools/` | `ToolRegistry` / `ToolExecutor` interfaces, `InMemoryToolRegistry`; the `ConstraintGuard` that filters tool schemas by declarative preconditions (ADR-0024); meta tools `file_read`, `file_write`, `grep`, `shell`, `ask_user`, registered deny-by-default from the `ToolsSettings` allow-list (`TOOLS_ALLOW`); `SidecarToolExecutor` (`access_client.py`), the executor that hands the four filesystem tools to the host sidecar when `ACCESS_ENABLED` is on (#203) |
| DB | `src/cortex/db/` | asyncpg pool, `DbSession` context manager, migration runner |

### Group 7 — modules

| Module | Path | Public seam |
|---|---|---|
| Sessions | `src/cortex/sessions/` | `SessionRepository`; lifecycle free functions in `policy.py` (`create_session`, `resume_session`, `add_user_message`, `end_session`, `get_or_create_session`, ADR-0011) |
| Memory | `src/cortex/memory/` | `FactStore` (CRUD + dedup; records each observation through `PostgresEvidenceStore`, which owns `facts.confidence`, ADR-0013), `EvidenceStore` (synchronous in-memory E1 contract), `ContextProvider` (the bundle seam, personality/ambient; the bundle types it returns live in `shared`), `FactExtractor` (ingestion), the latent-context inference (`ContextInferenceService`, `render_context`, the `FactType.CONTEXT` posterior as one Fact; see [bayesian-context.md](bayesian-context.md), ADR-0026); split from `MemoryService` per ADR-0003 |
| Validation | `src/cortex/validation/` | LogicEngine (strict Datalog parser + PyDatalog, and the general `evaluate_rule` seam the pattern detectors use), ConceptValidationService (ADR-0007) and ConceptDerivationService (LLM revision loop, `concept.validated`/`concept.rejected` events, #28/#29); abduction (`cortex.validation.abduction_prompt`, `.abduction_gate`, `.abduction_service`: `AbductionService` and `AbductionGate` — the model proposes, the engine judges twice, and only a survivor is stored as a low-confidence belief plus its explanation, `concept.abduced`; ADR-0028, [abduction.md](../models/abduction.md)); `ContextProvider.store_concept` stores only validated concepts |
| Goals | `src/cortex/goals/` | `Goal`, `GoalStep`, `GoalStatus` (`models.py`), `GoalRepository`, persistent/resumable goals (ADR-0004) |
| Minions | `src/cortex/minions/` | `MinionGateway`, `MinionRegistry`, `MinionEventHandler`; `MinionMQTTClient`. See [minion-protocol.md](minion-protocol.md) |
| Rules | `src/cortex/rules/` | `RuleRepository`, `RuleService` (create / record_use / sweep / archive / split / merge), the pure score in `scoring.py`, `render_rules`; the feedback queue (`FeedbackQueue`, `enqueue_turn`, `FeedbackDrain`) and the attribution seam the chat endpoints import (`AttributionRun`, #168-#172). See [rule-system.md](rule-system.md) |
| Learning | `src/cortex/learning/` | Echo State Network (`reservoir.py`), per-target readouts, `encoding.py`, `module.py` (ADR-0001); the symbolic pattern detectors in `patterns/` — a `.dl` rule catalogue over facts, evaluated by the validation `LogicEngine` and emitted as `pattern.detected` (ADR-0025, [datalog-detectors.md](datalog-detectors.md)) |
| Notifications | `src/cortex/notifications/` | `PushSubscription`, `Notification`, `NotificationKind`, `PushSubscriptionRepository` / `InMemoryPushSubscriptionRepository` / `PostgresPushSubscriptionRepository`, `notification_for_event`, `NotificationPublisher`; owns the `push_subscriptions` table and publishes outbound push payloads on `goal.completed`, `goal.failed` and `consent.requested` (ADR-0034, [mobile-notifications.md](mobile-notifications.md)) |

### Group 6 — host access

`src/cortex/hostaccess/` — the host process behind `cortex-host-access`
([host-access-sidecar.md](host-access-sidecar.md)): `policy.py` (load,
canonicalise, decide), `service.py` (policy → consent → execute → audit),
`audit.py` (the JSONL trail), `server.py` (FastAPI on a Unix socket) and
`__main__` (the argv). It is a separate deployable that runs with the user's
identity, so it sits above the group whose tools it executes and no container
module may import it: the container's end of the wire is
`tools/access_client.py`, reached through the tools door. It owns no table and
publishes no bus event.

### Group 5 — services

| Service | Path | Role |
|---|---|---|
| `ToolExecutorService` | `src/cortex/services/tool_executor.py` | Tool execution with circuit breaker, event emission, metrics |
| `MinionService` | `src/cortex/services/minion_service.py` | MQTT gateway → facts/events on the bus |

### Group 4 — agentic core

`src/cortex/agentic/` — `ContextBuilder`, `Reasoner`, `LoopExecutor`, `AgentLoop`, `PromotionNotices` (the `rule.promoted` buffer, #173), and in `models.py` the loop's own vocabulary: `Decision`, `DecisionType`, `Mode`, `Context`, `GoalContext`, `ChatResponse`, `GoalResult`, `MaxIterationsError`.
It no longer owns the system's shared vocabulary: the context bundle is
`shared/bundle.py` and the loop's events are `shared/loop_events.py` (#181), so
`memory`, `api`, `trace` and `eval` import those without importing the loop.
Full contract in [agentic-loop.md](agentic-loop.md).

### Group 3 — consumers

| Module | Path | Public seam |
|---|---|---|
| Eval | `src/cortex/eval/` | fixtures, runner, grader, judge, metrics, baseline, gate; the runner builds a real `AgentLoop` per task inside a sandbox. See [eval-system.md](eval-system.md) |
| Observability | `src/cortex/observability/` | Sessionless run lifecycle (`Run`, `ObservabilityService`), the structured clear-text debug-event seam (`DebugEvent`, `DebugEventType`, fail-open `record` with gap-free per-run `seq`), retention helpers (`RetentionPolicy`, `RetentionReport`, `run_retention_cleanup`); owns `runs` and `debug_events`. `loop_events` stays with `trace` and is never mixed with this module. |
| Trace | `src/cortex/trace/` | `TraceRepository`, `TraceRecorder` (consumes the `LoopEvent` stream), `Pseudonymizer`, `audit`. See [trace-system.md](trace-system.md) |

### Group 2 — orchestration

| Component | Path | Role |
|---|---|---|
| `ExecutionModule` | `src/cortex/execution/module.py` | Goal lifecycle events; chat/goal entry points; wires the trace consumer around the loop |
| `InteractionService` | `src/cortex/interaction/service.py` | Thin I/O facade over session policy |
| API | `src/cortex/api/` | FastAPI app, auth, routes |

### Group 1 — integration

| Component | Path | Role |
|---|---|---|
| `cortex-protocol` | `src/cortex_protocol/` | Shared, language-agnostic minion schemas + MQTT topics; separate distributable package, outside the `cortex` package and its contracts |
| `laptop-minion` | `laptop-minion/` | Standalone laptop sensor agent (own `pyproject.toml`, tests), outside the contracts |
| Composition root | `src/cortex/main.py` | `initialize_app()` wires everything |
| CLI | `src/cortex/cli.py` | `cortex <command>`; the operator's entry points into `rules`, `memory`, `safety` |

### The published interface (the door)

The ten modules below offer one surface each. The door is the package
`__init__.py`: `from cortex.memory import ContextProvider` is how another module
enters, and every other submodule is private to the module that owns it
(ADR-0023, long form in [module-api.md](module-api.md)). `interfaces` and
`models` stay open — they are the vocabulary modules share, not an
implementation — and the composition root (`main`, `cli`) may import anything,
because building the concretes is its job.

| Module | Published interface (`cortex.<module>`) | Private (protected) submodules |
|---|---|---|
| `memory` | `ContextProvider`, `FactStore`, `SUPPORTED_EVENT_TYPES`, `render_context` | `context_provider`, `fact_store`, `fact_extractor`, `conversation_extractor`, `evidence_store`, `inference`, `repository`, `backfill` |
| `rules` | `RuleService`, `render_rules`, `enqueue_turn` | `service`, `queue`, `render`, `scoring`, `repository`, `attribution`, `conflicts`, `feedback`, `splits`, `constants` |
| `tools` | 33 names — the `Tool` interfaces, the registry, the two executors (`DefaultToolExecutor` and the host-access `SidecarToolExecutor` with `PendingConsent` / `read_token`), `ConstraintContext` / `ConstraintGuard` / `ToolPrecondition`, the five meta tools and the three control constants (`ASK_USER_CONTROL`, `ASK_USER_TOOL_NAME`, `CONSENT_CONTROL`); `src/cortex/tools/__init__.py::__all__` is the list | `executor`, `registry`, `access_client`, `constraints`, `meta` |
| `goals` | `GoalRepository`, `InMemoryGoalRepository`, `PostgresGoalRepository` | `repository` |
| `execution` | `ExecutionModule`, `TurnBuffer`, `TurnStream`, `WireFrame`, `NoResumableTurn`, `encode_frame`, `ThreadRouter`, `TopicRouter`, `TopicRoute`, `TopicDecision`, `RoutingDecision`, `route_sessionless_message`, `ensure_goal_thread`, `ensure_background_thread`, `ensure_main_thread`, `find_consent_thread`, `find_ask_user_thread` | `module`, `turns`, `routing` |
| `validation` | `LogicEngine`, `ConceptValidationService`, `ConceptDerivationService`, `ground_atom`, `fact_atom`, `sanitize_value`, `RuleShape`, `ValidationResult`, `DerivationOutcome`, and the abduction surface (`AbductionService`, `AbductionGate`, `Hypothesis`, `HypothesisVerdict`, `abduction_prompt`, `parse_hypotheses`, `MAX_HYPOTHESES`, `MAX_CONTEXT_FACTS`, `ABDUCTION_PRIOR`, `ABDUCTION_SALIENCE`) | `abduction_gate`, `abduction_prompt`, `abduction_service`, `derivation_service`, `logic_engine`, `service` |
| `observability` | `ObservabilityService`, `PostgresRunRepository`, `RunRepository`, `DebugEventRepository`, `Run`, `RunKind`, `RunStatus`, `DebugEvent`, `DebugEventType`, `RetentionPolicy`, `RetentionReport`, `run_retention_cleanup` | `service`, `repository` |
| `trace` | `TraceRepository`, `TraceEvent`, `PostgresTraceRepository` | `recorder`, `audit`, `repository`, `pseudonymizer` |
| `hostaccess` | `AccessPolicy`, `AccessService`, `AuditLog`, `AuditRecord`, `PolicyDecision`, `PolicyError`, `create_access_app`, `decide`, `load_policy` | `policy`, `service`, `audit`, `server`, `__main__` |
| `notifications` | `PushSubscription`, `PushSubscriptionRepository`, `InMemoryPushSubscriptionRepository`, `PostgresPushSubscriptionRepository`, `Notification`, `NotificationKind`, `notification_for_event`, `NotificationPublisher` | `repository`, `publisher` |

The `protected` contracts in `pyproject.toml` — `<module> internals are private
to <module>`, one per module — name the private submodules fully qualified
(`cortex.memory.context_provider`, …) and are the single source; this table is a
view of them, not a second list to maintain. The door publishes
**names, not namespaces**: `from cortex.rules import render` is an edge on the
protected submodule, so `rules` publishes the function `render_rules` instead.
The remaining modules (`sessions`, `minions`, `learning`, `services`, `llm`,
`events`, `safety`, `db`, `config`, `logging`, `agentic`, `api`, `interaction`,
`eval`) are outside the ten: their internals are untouched and unprotected today. The
container never enters `hostaccess` at all — a `forbidden` contract, not just
the door, keeps `main`/`cli` out (L6).

### The laws of the module map

Nine invariants, each with the one thing that breaks it. The long form — the
per-law check and the test that fails — is the invariants table in
[module-api.md](module-api.md) § System invariants.

| Law | What breaks it |
|---|---|
| 1. A module is one bounded context, named by a `CONTEXT.md` term | a module name that needs "and" — review, the module map above |
| 2. Another module reaches a module only through its published interface | a `protected` contract red in `uv run lint-imports` |
| 3. Each stored table belongs to one module, which alone reads and writes it | a second module reading that table — review, § Persistence |
| 4. The module dependency graph is acyclic | `acyclic_siblings` red on a two-module cycle |
| 5. A call when the answer is needed, an event when others only react | a `LoopEvent` on the bus, or a system event turned into a return value — review, `CONTEXT.md` |
| 6. `shared` holds technical vocabulary only and imports no module | the `forbidden` contract for `cortex.shared` red |
| 7. A module's tests exercise it through its published interface | a test importing a protected submodule — review, deferred: `tests/` sits outside `root_package` |
| 8. A door must not import upward (a re-export runs on every submodule import) | a re-export reaching an upper group — `layers` red |
| 9. No module constructs another module's implementation | `ExecutionModule(agent_loop=loop)` without a goal repository |

## Dependency direction

```mermaid
flowchart TB
    subgraph G1[G1 integration]
        Protocol[cortex_protocol]
        Laptop[laptop-minion]
        Root[main]
        Cli[cli]
    end

    subgraph G2[G2 orchestration]
        API[api]
        Exec[execution]
        Inter[interaction]
    end

    subgraph G3[G3 consumers]
        Ev[eval]
        Obs[observability]
        Tr[trace]
    end

    subgraph G4[G4 agentic core]
        Loop[agentic]
    end

    subgraph G5[G5 services]
        Sv[services]
    end

    subgraph G6[G6 host access]
        HostAcc[hostaccess]
    end

    subgraph G7[G7 modules]
        Mem[memory]
        Val[validation]
        Sess[sessions]
        Goals[goals]
        Min[minions]
        Rul[rules]
        Learn[learning]
        Notif[notifications]
    end

    subgraph G8[G8 primitives]
        Events[events]
        LLM[llm]
        Tools[tools]
        DB[db]
    end

    subgraph G9[G9 foundation]
        Conf[config]
        Log[logging]
        Safe[safety]
    end

    subgraph G10[G10 shared]
        Shared[shared]
    end

    API --> Exec
    API --> Inter
    API --> Obs
    API --> Rul
    API --> Sess
    API --> Notif
    API --> Shared
    Cli --> Conf
    Cli --> LLM
    Cli --> Mem
    Cli --> Rul
    Cli --> Safe
    Exec --> Loop
    Exec --> Goals
    Exec --> Events
    Exec --> Obs
    Exec --> Sess
    Inter --> Sess
    Ev --> Loop
    Ev --> Conf
    Ev --> LLM
    Ev --> Mem
    Ev --> Rul
    Ev --> Sess
    Ev --> Shared
    Ev --> Tools
    Obs --> Conf
    Obs --> DB
    Obs --> Shared
    Tr --> Conf
    Tr --> DB
    Tr --> Ev
    Tr --> LLM
    Tr --> Sess
    Tr --> Shared
    Loop --> Events
    Loop --> LLM
    Loop --> Mem
    Loop --> Rul
    Loop --> Sess
    Loop --> Shared
    Loop --> Tools
    Sv --> Events
    Sv --> Mem
    Sv --> Min
    Sv --> Tools
    HostAcc --> Tools
    HostAcc --> Shared
    Mem --> DB
    Mem --> Events
    Mem --> LLM
    Mem --> Rul
    Mem --> Shared
    Val --> Events
    Val --> LLM
    Val --> Mem
    Sess --> DB
    Goals --> DB
    Min --> Events
    Rul --> DB
    Rul --> Events
    Rul --> LLM
    Learn --> Conf
    Learn --> Events
    Learn --> Mem
    Learn --> Val
    Notif --> DB
    Notif --> Events
    DB --> Conf
    LLM --> Conf
    LLM --> Tools
    Tools --> Conf
    Tools --> Safe
    Log --> Conf
```

Every arrow points down the ten groups and there is no cycle between two
modules (ADR-0022). `memory` and `agentic` both take the bundle and the loop's
events from `shared` instead of from each other, so the only edge between them
is `agentic → memory` (the loop renders the bundle). Consumers reach Memory
through the `ContextProvider` bundle seam, never through raw SQL or
`MemoryService` (the class no longer exists — ADR-0003).

## Composition root

`initialize_app()` in `src/cortex/main.py` applies migrations, then wires in order:
sessions → goals → trace → observability (`PostgresRunRepository` → `ObservabilityService`) → memory → rules → LLM factory → validation pipeline
(`LogicEngine` → `ConceptValidationService` → `ConceptDerivationService`) →
tool registry → `ToolExecutorService` → `ContextBuilder`/`Reasoner`/`LoopExecutor`/`AgentLoop`
→ `ExecutionModule` → `InteractionService` → optional `MinionService`.
The notification publisher (`PostgresPushSubscriptionRepository` → `NotificationPublisher`)
is constructed beside the executor and subscribed to `goal.completed`, `goal.failed` and
`consent.requested`; `AgentLoop` receives the sidecar executor as its `consent_gate` when
host access is enabled (ADR-0034). The
`ContextProvider` receives the `ConceptDerivationService` (validated concept
storage). The pattern detector is built before the tool registry (`PatternDetector` over
`builtin_catalogue()`, one `LogicEngine`, an emitter on the bus) and its hourly scan over the
recent facts of each projected type is a background task cancelled on shutdown. Repositories and
services are injected; the agentic core constructs nothing itself.

## Persistence

Migrations in `migrations/` (raw SQL, applied by `src/cortex/db/migrations/runner.py`):

| Table | Holds |
|---|---|
| `conversations`, `sessions`, `messages` | The single Conversation, its hidden threads (`sessions` rows with `kind`/`summary`/`conversation_id`) and messages (including per-run `run_id`) that feed context building |
| `facts`, `concepts` | Memory: typed facts (payload + confidence + layer + `vector(1536)` embedding, ADR-0008) and derived concepts |
| `evidence` | Facts: one accepted observation per row (`fact_id` FK, `source_type`/`source_id`, `value_hash`, `strength`, `observed_at`); `facts.confidence` is the posterior over active evidence (ADR-0013, [evidence-system.md](evidence-system.md)) |
| `goals`, `goal_steps` | Persistent, resumable goals |
| `minions` | Registered minions, state, last heartbeat |
| `api_keys` | Admin API tokens (hashed) |
| `loop_events` | Pseudonymized runtime traces (ADR-0017) |
| `runs`, `debug_events` | Sessionless runs (`conversation_id`, `thread_id`, `kind`, status, timing, usage) and structured debug events (owned by `observability`, ADR-0022; not mixed with `loop_events`). Retention tiers: visible turns + thread summaries until owner deletion; hidden `goal`/`background` raw transcript rows default 30 days; `debug_events` default 7 days; both windows configurable in `observability.*` and cleaned by `cortex debug:cleanup` (never touches visible turns or summaries) |
| `rules`, `rule_uses` | Learned rules and the ledger of their applications (ADR-0020, [rule-system.md](rule-system.md)) |
| `bn_cpts` | The latent-context network's learnable cells: one Dirichlet `counts` per (node, parent_state); the CPT is `counts / sum(counts)` at read time, `samples_seen` is derived (ADR-0026, [bayesian-context.md](bayesian-context.md)) |

## API surface

FastAPI routes under `src/cortex/api/routes/`: `chat` (POST `/chat`, POST
`/chat/stream`, GET `/chat/stream/resume`), `conversation` (GET `/conversation`, GET
`/conversation/pending-consent`), `debug` (read-only GET `/debug/threads`,
GET `/debug/threads/{thread_id}`, GET `/debug/runs/{run_id}`, GET
`/debug/runs/{run_id}/events`), `sessions`, `goals`, `minions` (admin),
`admin_auth`, `health`. SSE wire contract for `/chat/stream` is in
[agentic-loop.md](agentic-loop.md).

### Web console surface (`/console`)

`cortex.api.static_console` mounts the committed desktop SPA bundle from
`src/cortex/api/static/console/` at `/console` (`mount_console(app, static_dir)` called by
`create_api_app` after the `/ui` mount). The shell is unauthenticated like `/ui` and `/admin`,
carries no conversation data and no token, and every shell/asset response carries the pinned
`Content-Security-Policy` (`default-src 'self'; script-src 'self'; style-src 'self';
img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none';
frame-ancestors 'none'`) and `Cache-Control: no-cache`. Extension-less `GET` requests that
accept HTML fall back to `index.html` so client routes (`/console/debug`,
`/console/debug/threads/{id}?run={runId}`, `/console/voice`) resolve; missing assets and
traversal answer 404 and non-GET methods answer 405. The console client is the non-Python
package `web/` (Vite + TypeScript + React, no UI kit), consumes only the documented HTTP routes
(`GET /conversation`, `GET /conversation/pending-consent`, sessionless `POST /chat/stream`,
`GET /chat/stream/resume?turn_id=&after=`, and the four read-only debug GETs), keeps
`cortex.console.token` and `cortex.console.theme` in `localStorage`, mirrors
`mobile/lib/design/tokens.dart` and `CONSENT_OPTIONS`, renders untrusted content as text nodes,
and holds no policy (ADR-0032, [ADR-0037](adr/0037-web-console.md),
[web-console.md](web-console.md)). The built bundle is committed; no server route, table,
migration or existing wire shape changes.

### Debug seam, read-only debug API and retention

Every chat/goal/background **Run** (owned by `observability`, `runs`) records an
append-only stream of clear-text **debug events** (`debug_events`) through a
fail-open recorder: `run_started`, `thread_routed`, `context_assembled` (blocks +
truncation manifest), `prompt`, `model_response` (decision/text/reasoning, usage,
latency, model, stop info), `tool_start`/`tool_done` (name, call id, arguments,
output/error, duration), `consent_requested`/`consent_resolved`,
`thread_summary_updated`, `error` and `run_finished`. Events carry the
conversation/thread/run ids and a per-run `seq` starting at 1, gap-free and
monotonic (a failed insert logs a warning and does not consume a sequence
number). The agentic loop receives a structural `DebugSink` protocol and never
imports `observability`; the composition root injects the recorder. `loop_events`
remains the separate opt-in, pseudonymized trace store and the debug seam never
reads or writes it.

The debug API is read-only, authenticated by the existing bearer token
(`get_api_key`), returns 401 without it, 404 for an unknown thread/run and 422
for malformed filters; it accepts no mutating HTTP method. `GET /debug/threads`
searches (`q` over title/summary/message content) and filters hidden threads by
`kind`/`state` with `limit`/`before` pagination; `GET /debug/threads/{thread_id}`
returns the summary, newest-first runs and the hidden internal transcript (for
goal/background threads too); `GET /debug/runs/{run_id}` returns the Run record;
`GET /debug/runs/{run_id}/events?after_seq=&limit=` returns ordered events with
`next_after_seq`.

Retention (`cortex debug:cleanup`, `src/cortex/cli.py`): visible turns and thread
summaries stay until owner deletion; hidden `goal`/`background` raw transcripts
expire after `observability.hidden_transcript_retention_days` (default 30) and
debug events after `observability.debug_event_retention_days` (default 7). The
job is idempotent, uses strict `created_at < cutoff` predicates, and never
deletes visible turns, thread rows or summaries.

## Deployment

`docker-compose.yml`:

| Service | Image | Notes |
|---|---|---|
| `postgres` | `pgvector/pgvector:pg16` | Port 5432 (host: `${POSTGRES_HOST_PORT:-5433}`) |
| `mosquitto` | `eclipse-mosquitto:2` | Port 1883; broker config in `docker/mosquitto.conf` |
| `cortex` | built from `Dockerfile` | Port 8000; runs as the host uid/gid (`UID_ARG`/`GID_ARG` build args), `cap_drop: ALL`, `no-new-privileges`, read-only rootfs with tmpfs `/tmp` and `/home/cortex`; host safety store mounted at `/var/lib/cortex/safety`; depends on healthy postgres + mosquitto and the one-shot `safety-store` and `mosquitto-config` services (#120, ADR-0027) |
| `safety-store`, `mosquitto-config` | `busybox:1.36` | One-shot init containers: they create the safety store's subdirectories and hand both writable stores to the app user before it starts |
| `rizzo-pii` | pinned upstream `Rizzo-AI-Academy/rizzo-pii@v2.0.0` | Opt-in `--profile trace`; pseudonymization sidecar for trace capture |

CLI (`cortex <command>`, `src/cortex/cli.py`): `token:create`, `traces:cleanup`,
`debug:cleanup`, `rules:list`, `rules:show`, `rules:archive`,
`memory:backfill-embeddings`, `backup:create`, `backup:restore`, `undo`, `version`.

Backups and the safety store live at `SAFETY_STORE_DIR`
(`~/.local/share/cortex`), outside the repo and outside every Compose volume:
a backup inside the volume dies with `docker compose down -v`. The one-shot
`safety-store` service creates `backups/` and `snapshots/` and chowns the store
to the host user; each new dump is chowned to the store owner, mode `0600`.
The app runs as the host user (#120, ADR-0027), so the stores it writes are
handed over first: `safety-store` owns the safety store, and the one-shot
`mosquitto-config` service chowns the mosquitto config volume (where the app
writes `passwd.conf`) before `cortex` starts. `backup:*`
prefers a host `pg_dump`/`pg_restore` and falls back to
`docker compose exec` for the local Postgres; the pre-migration dump runs
inside the Cortex image, which ships PostgreSQL 16 client tools
([safety-net.md](safety-net.md), ADR-0021). The opt-in `shell` tool checks the
#148 deny-list and journals every denial or bypass; a pattern match is refused,
an unknown command still runs — it is a mitigation, not a sandbox. The real
trust boundary for host execution is the sidecar below.

### Host access sidecar (optional, host process)

`cortex-host-access` is not a Compose service: it is a process the user starts on
the host, running with their identity, serving `POST /v1/execute` and
`GET /v1/health` over a Unix socket (`$XDG_RUNTIME_DIR/cortex/access.sock`, or
`127.0.0.1:8787` with `--tcp`) and authenticating every call with the bearer
token in `~/.config/cortex/access-token`
([ADR-0027](adr/0027-host-access-sidecar.md)). It is used only when
`ACCESS_ENABLED=true`; off, the four filesystem tools execute in the container as
before. Compose gives the app five mounts — one named volume and four host
paths — and only one of the host paths is readable **and writable**:

| Mount | Mode | Carries |
|---|---|---|
| `mosquitto_config` (named volume) | `rw` | the broker's `passwd.conf` (minion tokens) |
| `./src/cortex/api/static` | `ro` | the static assets |
| `${HOME}/.local/share/cortex` | `rw` | the safety store: backups, snapshots, journal |
| `${XDG_RUNTIME_DIR:-/run/user/1000}/cortex` | `ro` | the sidecar's socket, and nothing else in that directory |
| `${HOME}/.config/cortex/access-token` | `ro` | the sidecar's bearer token |

The one read-write host path is the safety store, and that is why the sidecar's
audit trail lives outside it, at `~/.local/state/cortex/access-audit.jsonl` on
the host: a trail inside the store the container may write would be a trail the
untrusted side could append to, truncate or replace, so it would not be the
host's evidence (L9). The policy (`~/.config/cortex/access-policy.yaml`) is
never mounted at all: the container holds no host path authority, so a policy
decision cannot be made or read where a prompt injection could reach it (spec
L6). The sidecar reads the policy per request, adds no OS confinement — an
allowlisted program or an approved call runs with the user's own rights
([host-access-sidecar.md](host-access-sidecar.md) § Architecture notes).

The web console bundle is committed under `src/cortex/api/static/console/` and
shipped by the existing `COPY src/ ./src/` image step (the Python package root is
`src/cortex`): no runtime Node, no separate build stage and no extra volume are
needed. The `./src/cortex/api/static` read-only mount carries `/ui`, `/admin`
and the `/console` bundle alike; `web/` holds only the frontend source, tests
and `scripts/check-bundle.mjs`, which rebuilds and diffs the committed bundle in
the `web` CI job (Node 22).

## Configuration

`Settings` is composed of per-module slices handed to consumers by constructor
injection (ADR-0010): `database`, `llm` (provider, model, base_url, timeout,
judge model, pricing, circuit breaker), `mqtt` (broker_url, keepalive, reconnect),
`app` (host, port), `trace` (sidecar URL, timeout, retention), `logging`,
`learning`, `tools` (allow-list), `safety` (store dir, backup retention,
snapshot toggle, shell-guard bypass, pre-migration policy), `access` (the host
access sidecar: enabled, socket or loopback URL, token file, timeout, consent
TTL — off by default), `observability` (`hidden_transcript_retention_days`
default 30, `debug_event_retention_days` default 7; env namespace
`OBSERVABILITY_`). `config.yaml` carries
one optional section per slice. Sources rank `env > constructor arguments (config.yaml) > .env >
secrets dir` (ADR-0019), implemented by
`CortexSettings.settings_customise_sources` in `src/cortex/config/base.py`:
an exported variable beats the YAML section, the YAML section the loader passes
as a constructor argument beats `.env`, and `.env` beats the field default.

Each slice reads its own environment namespace: `DATABASE_URL`/`DB_POOL_*`,
`LLM_*` (plus the legacy `CIRCUIT_BREAKER_*` spellings), `MQTT_*`, `APP_*`,
`TRACE_*`, `LOG_*`, `LEARNING_*`, `TOOLS_*`, `SAFETY_*`, `ACCESS_*`,
`OBSERVABILITY_*`. The slices are nested fields of
the root, so a bare variable named after one (`APP`, `LLM`, `TRACE`, …) is read
as that slice and surfaces as a validation error rather than being ignored.

### System invariants

| Invariant (law) | Negation → test | Verified in |
|---|---|---|
| **CFG1** — an exported environment variable beats `config.yaml` for the same field | the YAML value is returned while the same variable is exported | `tests/config/test_loader.py::TestPrecedence::test_env_beats_yaml` |
| **CFG2** — with no variable exported, `config.yaml` beats `.env` and beats the field default | `.env`, or the default, is returned while the YAML section supplies that field | `::test_yaml_beats_dotenv`, `::test_yaml_beats_default` |
| **CFG3** — a constructor argument — the loader's YAML section, or any caller's kwarg — beats `.env` but loses to the environment, at the root and inside a nested slice | a nested kwarg wins while the matching variable is exported | `tests/config/test_models.py::TestSourcePrecedence::test_env_beats_nested_constructor_kwarg` |
| **CFG4** — no ambient environment variable configures a settings object during the test run | an ambient variable shifts an assertion | `tests/conftest.py::_no_ambient_settings_env` + `tests/config/test_models.py::TestSourcePrecedence::test_exported_variable_does_not_reach_a_test` + `tests/config/test_models.py::TestAmbientEnvGuard::test_every_settings_env_name_is_scrubbed` |
| **CFG5** — a YAML `${VAR}` whose variable is unset drops that key, so the variable or the default applies | the literal placeholder reaches the model | `tests/config/test_loader.py::TestPrecedence::test_unresolved_env_ref_falls_back_to_default` |
| **CFG6** — a missing `LLM_API_KEY` raises `ValidationError` naming `api_key`, whatever the precedence | a settings object is built without the secret | `tests/config/test_loader.py::TestSectionMapping::test_missing_api_key_still_fails_loudly`, `tests/config/test_models.py::TestMissingSecretFailsLoudly` |

The env-fallback sibling (`::test_unresolved_env_ref_falls_back_to_env_var`) is
not coverage for CFG5: under a precedence where the environment outranks
constructor arguments, a retained `${VAR}` placeholder would still be beaten by
the exported `LLM_BASE_URL`, so that test passes either way. Only the
default-fallback case, which deletes the variable, is failing-capable for the
placeholder drop.

## Testing and CI

`tests/` mirrors `src/` plus `tests/eval/` (the eval suites) and `tests/integration/`.
CI: `.github/workflows/ci.yml` (lint + unit + boundaries),
`.github/workflows/eval.yml` (eval gate, see [eval-system.md](eval-system.md)).

### Module boundaries

`[tool.importlinter]` in `pyproject.toml` is the fitness function for the
module map above (ADR-0022, ADR-0023, issues #167 and #187):

- a `layers` contract over the ten groups, in the order of the table;
- an `acyclic_siblings` contract over the same groups, so a same-group import
  is legal only while it closes no cycle;
- one `protected` contract per module whose surface is declared (`memory`,
  `validation`, `rules`, `tools`, `goals`, `notifications`, `observability`,
  `trace`, `execution`, `hostaccess`), plus one `forbidden` contract that keeps
  `shared` a kernel and one that keeps the container off `cortex.hostaccess`;
- `exclude_type_checking_imports = true`, set once under `[tool.importlinter]`
  as a session option, so a `TYPE_CHECKING` alias is not a runtime edge;
- **zero `ignore_imports`.** An exception list would turn design debt into a
  passing check; `tests/unit/test_module_boundaries.py` asserts neither
  whole-map contract grows one.

The `Boundaries` job in `.github/workflows/ci.yml` runs `uv run lint-imports`:
sixteen contracts kept — the two whole-map ones, the ten per-module `protected`
ones, one `forbidden` for `cortex.shared`, one `forbidden` keeping the container
off `cortex.hostaccess`, and the two legacy `rules` `protected` ones that keep
`cortex.rules.repository` and `cortex.rules.scoring`
private to `rules` — none broken. The legacy pair stays because it is stricter,
not because it is older: the `scoring` contract admits `cortex.rules` only, no
composition root, so consolidating it into the per-module contract would relax
an invariant. An upward runtime import, a two-module cycle, or an entry into a
module's implementation fails the job; the pair of documents moves together —
`pyproject.toml` and this file.
