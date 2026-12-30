# Botti-Agent

Personal AI agent system. Cortex provides the core LLM orchestration layer, with modules (Execution, Memory, Learning) consuming LLM services through a factory and client abstraction.

## Language

**LLMClient**:
Provider-agnostic abstract interface for LLM interactions. Each provider (OpenAI, Anthropic) implements this interface.
_Avoid_: LLM, model, provider client

**CircuitBreaker**:
State machine (CLOSED → OPEN → HALF_OPEN → CLOSED) that wraps an LLMClient to fast-fail when failures exceed a threshold within a time window. Prevents thundering-herd retry storms against a rate-limited provider.
_Avoid_: Retry handler, fallback, breaker

**CircuitBreakerLLMClient**:
Wrapper that implements the same interface as LLMClient and delegates calls through a CircuitBreaker. Transparent to callers — they receive normal return values when closed, `CircuitOpenError` when open.

**CircuitOpenError**:
Exception raised when a call is attempted while the circuit is OPEN. Carries `opened_at` and `retry_after` for recovery-aware retry logic.

**CircuitState**:
Enum: CLOSED, OPEN, HALF_OPEN. Represents the current state of a circuit breaker instance.

**LLMFactory**:
Creates LLMClient instances. Each consumer module (Execution, Memory, Learning) gets its own CircuitBreakerLLMClient with an independent CircuitBreaker, so failures in one module don't affect others.
_Avoid_: Factory, provider factory

**Published interface**:
The one surface a module offers the rest of the system — its package `__init__.py`, informally the door, plus `interfaces` and `models`, which stay open because they are shared vocabulary and not an implementation. Everything else in the module is private to it, and one `protected` contract per module makes that a CI check (ADR-0023). It publishes names, not namespaces: `from cortex.rules import render` is an edge on the private submodule, `from cortex.rules import render_rules` is the door.
_Avoid_: module API, facade

## Agentic Loop

**LoopEvent**:
A progress signal the AgentLoop emits for its caller (SSE, CLI) as it runs: thinking, text deltas, tool start/result, done, error. Caller-scoped — never published on the event bus.
_Avoid_: Stream event, loop bus event

**TextDeltaEvent**:
A unit of the loop's response text delivered to the caller. One event per response today (carrying the full text); multiple deltas per response are possible only if the reasoner ever streams tokens. Consumers append deltas and must never assume chunk size.
_Avoid_: Token event, streaming chunk

**ResponseDoneEvent**:
The loop's final-response signal, emitted once per response after the last TextDeltaEvent. Carries the full response text, the tool names used, and the iteration count — the metadata a non-streaming consumer needs for its final result. It also carries the accumulated token usage (`usage`) and the response latency in milliseconds (`latency_ms`).
_Avoid_: Done event, completion event, final event

**ConsentRequestedEvent**:
The loop's halt signal when a host call needs a human: the tool name, the call id, the question and the three answers (`approve`, `approve for this session`, `deny`). Terminal for the turn like `ask_user` but distinct from it: the pending call is re-issued verbatim on approval, whereas a clarifying question expects the model to ask again. Nothing of the halted round is persisted.
_Avoid_: Approval prompt, permission event, consent dialog

**PendingConsent**:
The exact tool call a session is waiting on after a `consent_required` answer: the call, its arguments, the question and a TTL (900 s by default), held by the container's executor for that session. Neither a Cortex table nor a loop state — the loop finds it through the `ConsentGate` before the reasoner runs. An approval re-issues the call verbatim; a denial, or an approval that expired, answers it with `permission denied`, and nothing executes. The feature model's state-chart entity "pending tool call" is this record followed through its lifecycle.
_Avoid_: approval queue, permission request, consent state machine, PendingCall

**Drain wrapper**:
The consumer that takes the loop's streaming progress and reduces it to a single final response, discarding intermediate signals (thinking, tool activity). Uses the stream when progress matters; uses the drain when only the result matters. Loop errors surface unchanged — the drain never swallows or rewraps them.
_Avoid_: Convenience wrapper, non-streaming call, response collector

**SSE adapter**:
The consumer that serializes LoopEvents to SSE frames for the streaming chat endpoint (`/chat/stream`). The wire name of each frame IS the event's `event_type` — one vocabulary, no mapping table — and frames are explicit and minimal: the `done` frame renames `message`→`final_message` and `tools_used`→`tool_calls`. A loop error ends the stream with an `error` frame carrying the error text and code; session lookup happens before the stream starts, so a missing session is an HTTP 404, not an in-stream error.
_Avoid_: Stream adapter, SSE endpoint, chat stream

**System Event**:
An event published on the Cortex event bus for any module to consume (e.g. goal.created, concept.rejected). Distinct from LoopEvent: system events are system-wide domain information; LoopEvents are per-caller progress.
_Avoid_: Domain event, bus event

**Tool precondition**:
A declarative condition a tool must satisfy to be offered to the model at all — a condition name, its parameters, and a why. Evaluated before the model chooses a call, so it can inspect the environment and context but never the call's arguments.
_Avoid_: guard clause, requirement, capability check

**Constraint guard**:
The filter in `ContextBuilder.build()` and `build_quick()` that removes tool schemas whose tool precondition a checker proves false. Runs on every iteration, so a tool that becomes usable again reappears on the next one; a tool with no precondition, an unknown condition, an unknown tool or a failing checker is kept.
_Avoid_: tool filter, permission layer, sandbox

## Sessionless conversation

Term definitions for the single-conversation model and its hidden internal work. Specified in
[`docs/specs/sessionless-conversation.md`](docs/specs/sessionless-conversation.md), documented in
[`docs/specs/sessions.md`](docs/specs/sessions.md); decision in
[ADR-0036](docs/adr/0036-sessionless-conversation.md).

**Conversation**:
The one persistent conversation per Cortex installation that every client and bearer token shares. It is the only conversation the user experiences; it is not a session list. The visible timeline is a read model projecting turns from its visible threads (`main`, `topic`, `legacy`).
_Avoid_: session, chat, thread

**Thread**:
A hidden container of messages and runs inside the Conversation, stored as a `sessions` row with `conversation_id`, `kind` (`main`, `topic`, `goal`, `background`, `legacy`), `title` and `summary`. A `main` thread is the interactive default; goals and background tasks get hidden threads; legacy sessions stay `kind='legacy'`.
_Avoid_: session, channel, topic (bare)

**Legacy session**:
A pre-sessionless client's session, kept wire-compatible through `/sessions` and stored as a hidden `legacy` thread linked to the Conversation. Its `/chat`, `/chat/stream`, `/chat/stream/resume` and `/sessions/{id}/pending-consent` contracts are unchanged.
_Avoid_: old session, migrated session

**Run**:
One execution of a thread — a sessionless chat turn, a goal run or a background task — with a stable `run_id`, `conversation_id`, `thread_id`, kind, status (`pending` → `running` → `completed`/`failed`/`cancelled`), timing, token totals and optional `goal_id`. Messages produced by a run carry its `run_id`.
_Avoid_: execution, job, trace

**Thread summary**:
A bounded textual summary stored on a Thread with a `summary_through_message_id` watermark; sibling threads contribute only their summaries to cross-thread context, and visible summaries stay until owner deletion.
_Avoid_: context window, memory, digest

**Topic routing**:
the deterministic-first routing policy for a sessionless message: consent/ask_user owners first, then the `main` default, then an injected small topic router that may reuse or create a `topic` thread; every decision is recorded as a `thread_routed` debug event.
_Avoid_: intent detection, classifier

**Debug event**:
One append-only, clear-text structured process record scoped to a Run (`run_started`, `thread_routed`, `context_assembled`, `prompt`, `model_response`, `tool_start`, `tool_done`, `consent_requested`, `consent_resolved`, `thread_summary_updated`, `error`, `run_finished`) with a per-run monotonic `seq` starting at 1 and the conversation/thread/run ids. Stored in `debug_events` (observability module, default 7-day retention); distinct from the opt-in pseudonymized `loop_events` trace store.
_Avoid_: trace, log line, loop event

**Debug sink**:
The structural `DebugSink` protocol defined on the agentic side (`record(kind, payload) -> None`) so the loop can emit debug events without importing the observability module; the composition root injects the observability recorder, and a sink failure is fail-open (logged, never changes the turn).
_Avoid_: logger, exporter, trace recorder

## Web console

Term definitions for the desktop browser client and its read-only debug panel. Specified in
[`docs/specs/web-console.md`](docs/specs/web-console.md), designed in
[`docs/design/web-console.md`](docs/design/web-console.md); decision in
[ADR-0037](docs/adr/0037-web-console.md).

**Web console**:
The desktop-first browser client served by the existing FastAPI app at `/console` from the
committed Vite + TypeScript + React bundle (`src/cortex/api/static/console/`, source in `web/`).
It opens on the one continuous conversation from `GET /conversation` (no session list), sends
sessionless `POST /chat/stream` turns and resumes a cut turn with
`GET /chat/stream/resume?turn_id=&after=`, authenticates every API call with the existing bearer
token stored in `localStorage` under `cortex.console.token`, mirrors the warm Cortex design
tokens from `mobile/lib/design/tokens.dart`, and reserves a disabled voice slot. It consumes
the API over HTTP only and holds no policy (ADR-0032).
_Avoid_: web UI (bare), session page, browser client (when the Flutter client is meant)

**Debug panel**:
The read-only `/console/debug` surface over the four shipped debug GET endpoints
(`GET /debug/threads`, `/debug/threads/{id}`, `/debug/runs/{id}`,
`/debug/runs/{id}/events`), with deep links `/console/debug/threads/:threadId?run=:runId`. It
lists searchable/filterable hidden threads of every kind (`main`, `topic`, `goal`, `background`,
`legacy`), a thread's newest-first runs and hidden internal transcript, and a run's ordered
timeline for all twelve `DebugEventType` kinds with a raw JSON payload viewer, client-side
filters, a live tail only while the run is `running`, and the retention notice (7-day debug
events, 30-day hidden transcripts). It issues GET only and exposes no replay, edit, delete or
re-run control.
_Avoid_: admin panel, debug drawer, logs page

**Turn view**:
The client component that renders one conversation turn from the shared part model — reasoning
block, markdown text runs, tool cards (name, running/success/error, duration, expandable
output/error), `ask_user` cards with option chips and free-text composer, consent cards with the
exact `CONSENT_OPTIONS` labels frozen after one answer, and inline error parts with explicit
Retry. Parts are immutable records updated in place by id; `tool_done` resolves its card by
`tool_call_id` (orphan results dropped, unmatched calls left unresolved), and the `done`
frame's `final_message` never duplicates an already-rendered `ask_user` question.
_Avoid_: chat bubble, message widget, turn card

## Notifications

Term definitions for the Android client's notifications. Specified in
[`docs/specs/mobile-notifications.md`](docs/specs/mobile-notifications.md); decision in
[ADR-0034](docs/adr/0034-mobile-notifications-ntfy.md).

**Notification**:
The user-visible alert on the paired phone for a Cortex event — a goal ending, a consent request
a turn halted on, a turn ending while the app is backgrounded. Local when the app is alive, push
over self-hosted ntfy when it is not. A hint, never the source of truth: the goal, session and
pending consent stay in Cortex, and losing a notification loses nothing.
_Avoid_: alert, ping, toast

**Notification event**:
The structured fact a notification is raised from: a goal's terminal status, a pending consent,
or a turn's end or halt. Carries ids and facts — never a pre-rendered title or body, and never
an answer to a consent request.
_Avoid_: push message, payload

**Push subscription**:
One phone's UnifiedPush endpoint registered with Cortex so the server can publish a notification
to it through the self-hosted ntfy server. A destination, not a credential: the API token
remains the only credential.
_Avoid_: device, channel, topic

## Memory

**Fact**:
A unit of knowledge Cortex stores about the user and their world: a symbolic representation (`symbolic_repr`), a natural-language form, a confidence, a mutability, and a payload. Facts are observed directly, extracted from conversations, or derived.
_Avoid_: memory item, knowledge unit, note

**Confidence**:
The posterior probability that a Fact is true, in [0, 1]. Computed by a Bayesian odds update over accumulated Evidence; pinned at 1.0 for Static Facts. Serves as the base of relevance ranking and the `min_confidence` retrieval threshold.
_Avoid_: certainty, trust score, strength

**Evidence**:
An observation that updates a Fact's confidence — a sensory event, a user confirmation, or an LLM extraction touching the same symbolic representation. Carries a source type (sensor, user_confirm, llm), a strength (the confidence of the ingested fact), and a timestamp. Deduplicated per (source, source_id, fact) within a time window.
_Avoid_: proof, confirmation, data point, supporting observation

**EvidenceStore**:
The module that records Evidence and recomputes Fact confidence through the Bayesian update. Owns the deduplication window and the likelihood-ratio constants.
_Avoid_: confidence engine, scorer, confidence store

**Likelihood ratio (LR)**:
The per-source constant encoding how strongly a full-strength Evidence of that source moves a Fact's confidence — the calibration point of the Bayesian update.
_Avoid_: weight, importance, source reliability

**Abduced hypothesis**:
A candidate explanation Cortex is considering for an observation it cannot yet account for: "the user may be unwell" explains being at home at 14:32. It is proposed by the model, accepted only when the logic engine proves that it, if true, would entail the observation, and stored as a low-confidence `FactType.CONCEPT` belief (`confidence` from the EvidenceStore, never the model's number) whose `payload` names the observation and the judged proof chain. Later Evidence with the same `symbolic_repr` confirms or raises it through the normal path; retraction removes it.
_Avoid_: guess, hypothesis concept, theory

**Abduction gate**:
The two engine calls that decide a candidate: the observation must follow from the hypothesis and its bridging rules, and must *not* follow without the hypothesis. A hypothesis that explains nothing is rejected, and a rejected candidate is never stored and never shown.
_Avoid_: validator, entailment check, hypothesis filter

**Explanation**:
The `Concept` an accepted Abduced hypothesis leaves behind: `derivation_method="abduction"`, the judged proof chain and, as source facts, the observation and the belief. Its `confidence` is a snapshot of the belief at derivation time — the Fact is the live belief.
_Avoid_: justification, rationale, derivation

## Context inference

Term definitions for the latent-context Bayesian network. Specified in
[`docs/specs/bayesian-context.md`](docs/specs/bayesian-context.md); decision in
[`docs/adr/0026-bayesian-context-inference.md`](docs/adr/0026-bayesian-context-inference.md).

**Latent context**:
The user's probable state — working, commuting, resting, socialising or sleeping —
which nothing observes directly; it is inferred from a location, an activity and a
calendar entry. `ContextState` is the closed set of values the network can answer.
_Avoid_: mood, situation, user mode

**Posterior**:
The distribution `P(latent context | evidence)` computed by variable elimination over
the hand-crafted network, together with the evidence it came from. It is persisted as
one `FactType.CONTEXT` Fact, refreshed every reasoning step — never a history
(`ContextPosterior`). The *Confidence* entry applies — here the posterior probability
of the named state — with the one difference that it is written by the model rather
than by the evidence engine.
_Avoid_: prediction, guess, score, best state

**CPT cell**:
One `bn_cpts` row: the Dirichlet `counts` of a node given its parents. The conditional
distribution is derived at read time (`counts / sum(counts)`) and `samples_seen` is
their sum — the sufficient statistic, never a stored normalisation. Only `location`
and `activity` have cells; the diagnostic `user_state` table is hand-written.
_Avoid_: probability table, weight, frequency

**Prior fallback**:
The rule that a cell below `SAMPLE_THRESHOLD` contributes exactly its hand-written
prior — the same posterior as if the stored row did not exist — so sparse data cannot
produce a confidently wrong posterior.
_Avoid_: smoothing, default value, cold start, shrinkage

## Rules

Term definitions for the learned-rule system. The decision is in
`docs/adr/0020-learned-rules.md`; the mechanics in
`docs/specs/rule-system.md`.

**Rule**:
A learned prescription Cortex applies when a condition holds — condition →
action → rationale. Distinct from a Fact: a Fact is scored on whether it is
true, a Rule on what happened each time it was followed. Rules start in staging
until enough positive evidence accumulates, are split when a correction shows
them too broad, and are merged when the set grows.
_Avoid_: instruction, policy, preference, guideline

**Rule confidence**:
The posterior probability that following a Rule goes well, in [0, 1]. Computed
by the same logit-space odds update as Fact Confidence, but over the outcomes of
the Rule's uses instead of observations of truth.
_Avoid_: score, rating, truth probability

**Staging**:
The state of a Rule that is still being tried. A staged Rule is in the context
like any other Rule and declares itself to the user in one line whenever it is
applied. Promotion to definitive requires confidence ≥ 0.9, at least 3 positive
uses and at least 2 distinct sessions.
_Avoid_: probation, trial, candidate, pending

**Split**:
The replacement of one Rule by two complementary Rules with disjoint conditions,
triggered by a correction showing the Rule is too broad. The Rule preserving
the parent's behaviour inherits its state and the uses that fall in its
condition; the new one starts in staging and takes the uses in its own.
_Avoid_: refinement, exception, derivation, parent/child rules

**Merge**:
The fusion of several Rules into one covering the union of their conditions.
Proposed by Cortex, always approved by the user. The fused Rule takes the union
of the evidence and is definitive only if all its parents were.
_Avoid_: consolidation, generalization, grouping

**Use attribution**:
The decision, taken after the turn by the feedback classifier, of which Rules
were actually applied. A Rule present in context but not applied takes no
score, and every use records the situation it was applied to, which is what
lets a Split redistribute history instead of copying it.
_Avoid_: declared use, cited rules, relevance

**Feedback classifier**:
The asynchronous LLM component that attributes uses and categorises the user's
next message per Rule — approval, implicit acceptance, correction of the
decision, scope correction, or neutral. It reads the turn's reasoning as well
as its text, where the model produced any. It returns a category, never a
number: the weight comes from the table, because a model's confidence in
itself is not calibrated.
_Avoid_: grader, evaluator, scorer

**Rule proposal**:
A candidate Rule produced by the same classifier pass that attributes uses: condition,
action, rationale and origin. Born from a dictation (created definitive) or from a
correction no active Rule covers (created in staging). It passes the conflict check
before it is stored; it is never a stored entity in itself.
_Avoid_: suggestion, candidate rule, draft rule

**Feedback**:
The classifier's verdict on one turn: the uses it attributes (Rule id + outcome
category) and at most one Rule proposal. Distinct from an Outcome, which is the single
category of one use.
_Avoid_: signal, score, judgement

**Promotion line**:
The one fixed sentence a promotion produces — `Rule confirmed: <condition> → <action>` —
carried as the first line of the next chat response. It is not the model's text: it
never enters the session history and never reaches the classifier.
_Avoid_: announcement, notice, notification banner

**Feedback queue**:
The persisted set of turns that had Rules in context, got a user reply and are not
attributed yet. It is what lets attribution survive a provider outage or a restart; an
entry older than the Rule validity window is dropped, because a use that old would
contribute nothing.
_Avoid_: outbox, retry buffer, dead letter queue

**Reasoning**:
The model's own account of why it acted, produced out of band by reasoning
models and normalised by the provider into an inline `<think>...</think>` block
(ADR-0018). Distinct from the loop's `thinking` event, which carries a
placeholder and no model thought.
_Avoid_: thinking event, chain of thought, scratchpad

**Rule declaration**:
The one-line notice the **model** writes in its response when it applies a
staged Rule, so the user can confirm or correct it. It follows a prompt
instruction and is best-effort: it is written before the turn ends, while use
attribution is decided after. Definitive Rules are silent — only the use
attribution records them.
_Avoid_: announcement, notice, trace

## Patterns

Term definitions for the symbolic pattern detectors. The format and invariants
are in [`docs/specs/datalog-detectors.md`](docs/specs/datalog-detectors.md); the
decision in ADR-0027. Distinct from the learned-rule system above: a Rule is a
prescription scored by its uses, a Pattern rule is a query that fires over facts.

**Pattern rule**:
A declarative Datalog clause stored as a `.dl` file with a name, a window and
the output names of its head, evaluated over the projection of the facts inside
that window. It fires or it does not, and every firing cites the fact ids that
support it. Adding one is adding a file, not a code path.
_Avoid_: rule (bare — that is a learned Rule), detector, heuristic

**Pattern detector**:
The loop that evaluates a pattern catalogue over the facts, enforces each rule's
window, turns an answer into a Pattern match with its provenance and publishes
`pattern.detected` for patterns not already announced. One loop for every rule.
_Avoid_: rule engine, analyzer, classifier

**Fact projection**:
The step that turns a `Fact` into ground Datalog atoms, carrying what the rule
language cannot: the fact's occurrence order inside its group and its value band
(an amount at 0.1 precision). One projector per fact type, and the fact id is
always the atom's last argument.
_Avoid_: atomizer, encoder, featurizer

**Pattern match**:
One ground answer of a pattern rule: the rule, the values it bound, the
supporting facts in derivation order, and the confidence the detector derives
from them (the weakest cited fact).
_Avoid_: detection, hit, finding

## Evaluation

Term definitions for the eval system. The suites, harness, grading, judge and
CI gate are specified in [`docs/specs/eval-system.md`](docs/specs/eval-system.md);
decisions in ADR-0014/0015/0016.

**Eval Task**:
A self-contained evaluation case with an annotated goal state (filesystem, database, or exact answer). Scripted user turns drive the loop; the graded outcome is the final state, not the transcript.
_Avoid_: test case, scenario, golden example

**pass^k**:
The probability that all k trials of a task succeed. The consistency metric for agent behavior — more meaningful than average success for a user-relying agent.
_Avoid_: accuracy, success rate

**Trajectory Judge**:
An LLM that evaluates the problem-solving path of a failed Eval Task, producing partial credit and a diagnosis. Never the pass/fail oracle — that role belongs to the goal state.
_Avoid_: LLM grader, evaluator model

**Partial Credit**:
How far an agent progressed toward the goal state before failing, as scored by the Trajectory Judge. Captures the continuum of success ("identified the problem but botched the refund").
_Avoid_: score, quality grade

**Capability Eval** (removed):
Measured raw model behaviour on single-message questions. Removed — loop and
refusal cover the surfaces that matter for a personal agent. Kept as a tombstone
so future readers know it existed and why it's gone.
_Avoid_: quality eval


**Regression Eval**:
A suite asking "does Cortex still do everything it used to?" — should sit near 100% pass; a drop is a bug signal.
_Avoid_: smoke test

**Eval Baseline**:
The recorded metrics of a suite on a known-good run; nightly changes are compared against it, and gates trigger only on gross regressions in v1.
_Avoid_: reference, benchmark score

**Golden Set**:
The versioned ground-truth data in git (task fixtures, goal states, audit labels). Kept private — never fed to prompts, training, or the learning loop.
_Avoid_: dataset, eval data

## Trace & Audit

Term definitions for opt-in runtime traces. The capture/audit pipeline is
specified in [`docs/specs/trace-system.md`](docs/specs/trace-system.md);
decision in ADR-0017.

**Trace**:
The persisted, opt-in record of one session's agent-loop event stream (thinking, text, tool start/result, done, error + usage/latency), stored pseudonymized so it carries no real PII. Distinct from the conversation (the `messages` table, which feeds the context builder) and from a transcript (the in-memory `Sequence[LoopEvent]` the judge consumes).
_Avoid_: log, telemetry, conversation history

**Trace Recorder**:
The consumer of the loop's event stream that persists each event (pseudonymized) for a session, wired only when the session has tracing enabled. A consumer alongside the SSE adapter and the drain — never a change inside the loop.
_Avoid_: logger, exporter, telemetry sink

**PII Gateway**:
A separate feature that pseudonymizes the context before any API model call and restores the real values locally from the response, so frontier models never see real PII. Depends on a pre/post-hook seam Cortex does not yet have.
_Avoid_: redaction layer, scrubber

**Alias dictionary**:
The local placeholder→real-value mapping produced by the pseudonymizer (rizzo-pii). Stays on the user's machine, never in the Cortex DB, and is never sent to any API model.
_Avoid_: keyring, mapping table, vault

**Pre/post hook**:
A seam that wraps LLM calls — a pre-hook (transform outbound context) and a post-hook (transform inbound response, resolve aliases in tool arguments). Required by the PII Gateway; not present in Cortex today.
_Avoid_: middleware, interceptor, plugin

## Safety Net

Term definitions for the backup/snapshot/journal net. Specified in
[`docs/specs/safety-net.md`](docs/specs/safety-net.md); decision in ADR-0021.

**Safety store**:
The user-owned directory `~/.local/share/cortex` (or `SAFETY_STORE_DIR`) holding database backups, file snapshots and the journal. It lives outside the repo and outside every Docker volume, so a volume wipe or a repo reset cannot destroy both the data and its net.
_Avoid_: backup folder, .cortex

**Snapshot**:
A byte-for-byte private copy of a file taken before `file_write` overwrites it, stored under `snapshots/<journal-id>/original` with the original permission bits recorded in the journal.
_Avoid_: backup copy, version

**Journal**:
The append-only JSONL file `journal.jsonl` in the safety store: one line per destructive action (`file_write`, `shell`, later DB), plus `shell_guard` disabled markers and `undo`/`abort` markers. Status is derived by scanning markers; lines are never rewritten or deleted.
_Avoid_: log, audit trail

**Undo**:
The explicit user command `cortex undo last` (or `cortex undo <journal-id>`) that restores a file snapshot and appends an `undo` marker. It acts on the same filesystem namespace as the write; it prints the manual recipe for actions it cannot restore.
_Avoid_: rollback, revert

**Shell guard**:
A table-driven deny-list in `src/cortex/safety/shell_guard.py` checked by the opt-in `shell` tool: a matching command is refused with its pattern name and reason, journaled, and never executed. `SAFETY_SHELL_GUARD=false` is an explicit, journaled bypass. It is a mitigation, not a sandbox; #120's host sidecar is the real trust boundary.
_Avoid_: sandbox, approval prompt, command filter

## Mobile client

Term definitions for the Android client's offline behaviour. Specified in
[`docs/specs/mobile-offline-resume.md`](docs/specs/mobile-offline-resume.md); decision in ADR-0035.

**History cache**:
The app's local read model of the sessions list and the opened sessions' turns, saved on the device and cleared by unpair. It is never authoritative: the server's database is the truth, and cached state shown without the server is marked stale.
_Avoid_: offline database, local mirror, sync store

**Turn buffer**:
The server's bounded, process-local record of a session's latest turn: its `turn_id`, the clear-text wire frames from seq 1, and its terminal status. Separate from `loop_events`, which is the opt-in pseudonymized trace store.
_Avoid_: resume log, event store (bare), trace buffer

**Resume cursor**:
The `seq` of the last frame the app received for a turn, sent back as `after` to `GET /chat/stream/resume`. The replay continues at `cursor + 1`; the turn's `turn_id` anchors the buffer.
_Avoid_: last-event-id (the SSE header name is not the model term), offset

## Workflow and CI

Term definitions for the mechanical gates the tree is checked by. Specified in
[`docs/specs/guards-ci.md`](docs/specs/guards-ci.md); decision in ADR-0031.

**Guard (mechanical)**:
A script that re-derives a fact from the tree and exits non-zero when the tree and the fact disagree. Not the same thing as a Constraint guard, which filters tool schemas at runtime.
_Avoid_: constraint guard, linter, checker

**Feature model** / **System map**:
`docs/models/<feature>.md` is the authored model of one feature; `docs/models/README.md` is the generated system map (the levels projection) — regenerated by `guards/system_map.py --write`, never edited.
_Avoid_: model (bare — that is an LLM model), index, level table
