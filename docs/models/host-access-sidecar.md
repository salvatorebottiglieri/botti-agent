---
feature: host-access-sidecar
area: hostaccess
entities: [PendingCall]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/205
---

# Model: host-access-sidecar

A tool call the model made, and what has to happen before it reaches the user's
filesystem. The feature is #120; this model is the one its lifecycle inventory
asks for — the **pending tool call** — plus the records around it. Spec:
`docs/specs/host-access-sidecar.md`; design: `docs/design/host-access-sidecar.md`;
decision: [ADR-0025](../adr/0025-host-access-sidecar.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| Pending tool call | yes — policy-allowed → executing → done; consent-required → approved → executing, or denied / expired; sidecar-unreachable → error | required, see [Pending tool call](#pending-tool-call) |
| `AccessPolicy` | no — read from disk per request, immutable once parsed; it is a value, not a thing with states | — |
| `AccessRequest` | no — one frozen envelope, built and sent | — |
| `AccessResponse` | no — one frozen answer, decoded and mapped to a `ToolResult` | — |
| `ConsentGrant` | no — the human's decision, carried on one re-issued request | — |
| `PendingConsent` | no — a record of the exact call awaiting an answer (its TTL is read, never transitioned); the movement belongs to the pending tool call above | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| Loop | module | src.cortex.agentic.loop | `src/cortex/agentic/loop.py` |
| Executor | symbol | src.cortex.tools.access_client.SidecarToolExecutor.execute | `src/cortex/tools/access_client.py` |
| PendingCall | entity | PendingConsent | `src/cortex/tools/access_client.py` |
| ConsentTurn | symbol | src.cortex.agentic.loop.AgentLoop._consent_turn | `src/cortex/agentic/loop.py` |
| Event | entity | ConsentRequestedEvent | `src/cortex/shared/loop_events.py` |
| Chat | route | src.cortex.api.routes.chat.chat_stream | `src/cortex/api/routes/chat.py` |
| ExecuteRoute | route | POST /v1/execute | `src/cortex/hostaccess/server.py` |
| HealthRoute | route | GET /v1/health | `src/cortex/hostaccess/server.py` |
| Service | symbol | src.cortex.hostaccess.service.AccessService.handle | `src/cortex/hostaccess/service.py` |
| LoadPolicy | symbol | src.cortex.hostaccess.policy.load_policy | `src/cortex/hostaccess/policy.py` |
| Policy | symbol | src.cortex.hostaccess.policy.decide | `src/cortex/hostaccess/policy.py` |
| Audit | symbol | src.cortex.hostaccess.audit.AuditLog.record | `src/cortex/hostaccess/audit.py` |
| Request | entity | AccessRequest | `src/cortex/shared/access.py` |
| Response | entity | AccessResponse | `src/cortex/shared/access.py` |
| Grant | entity | ConsentGrant | `src/cortex/shared/access.py` |
| Reply | symbol | src.cortex.shared.access.parse_consent_reply | `src/cortex/shared/access.py` |
| HostTool | symbol | src.cortex.tools.meta.file_write.FileWriteTool.execute | `src/cortex/tools/meta/file_write.py` |

## Flow

```mermaid
flowchart LR
  Loop[Loop: a tool call in the turn] --> Executor[Executor.execute]
  Executor -->|Request: AccessRequest, consent null| ExecuteRoute[ExecuteRoute: POST /v1/execute]
  ExecuteRoute --> Service[Service.handle]
  Service --> LoadPolicy[LoadPolicy: re-read per request]
  LoadPolicy --> Policy[Policy: decide]
  Policy -->|allowed by a root or the allowlist| HostTool[HostTool: the host's own tool]
  Policy -->|needs a human| Service
  Service --> Audit[Audit: one line per decision]
  HostTool --> Response[Response: AccessResponse]
  Response --> Executor
  Service -->|consent_required, still 200| Response
  Executor -->|policy allowed or consented| Loop
  Executor --> PendingCall[PendingCall: the exact call armed with a TTL]
  PendingCall -->|control=consent_required| Event[Event: ConsentRequestedEvent]
  Event --> Chat[Chat: the consent_requested SSE frame]
  Chat -->|the human answers| ConsentTurn[ConsentTurn]
  ConsentTurn --> Reply[Reply: parse_consent_reply]
  Reply --> Grant[Grant: ConsentGrant on the same call_id]
  Grant --> Executor
  Executor -->|the socket, the token or the policy is gone| Failed[a failed ToolResult, the turn continues]
  HealthRoute[HealthRoute: GET /v1/health, no token] --- ExecuteRoute
```

## Sequence

```mermaid
sequenceDiagram
  participant L as Loop
  participant E as Executor
  participant S as Service (host)
  participant H as Human (chat)

  L->>E: execute(shell "rm -rf /tmp/x", session_id)
  E->>S: POST /v1/execute (Request, consent null)
  S->>S: LoadPolicy, then Policy: not in shell_allowlist
  S->>S: Audit: consent-required
  S-->>E: Response(status: consent_required, reason)
  E->>E: PendingCall armed (PendingConsent, 900 s)
  E-->>L: ToolResult(control=consent_required)
  L->>H: Event (ConsentRequestedEvent)
  Note over L: the turn halts, nothing of that round is persisted
  H->>L: "approve" | "approve for this session" | "deny"
  L->>L: ConsentTurn -> Reply (parse_consent_reply)
  L->>E: resolve_consent(session_id, decision)
  E->>S: POST /v1/execute (same Request, Grant on the same call_id)
  S->>S: the grant names this call: execute
  S->>S: Audit: consented
  S-->>E: Response(status: ok, output, execution_time_ms)
  E-->>L: ToolResult(success=True, output)
```

## State machines

### Pending tool call

One call, from the model's `ToolCall` to a `ToolResult` (or a halt). The first
three transitions are exclusive: `Policy.decide` answers allowed, consent needed,
or the request never arrives at all.

```mermaid
stateDiagram-v2
  %% Pending tool call
  [*] --> PolicyAllowed : Policy says an allowed root, or an allowlisted simple command
  [*] --> ConsentRequired : Policy needs a human (write, delete, shell-other)
  [*] --> Unreachable : no socket, no token, or the policy file answers 503
  PolicyAllowed --> Executing : the host runs the tool as the user
  ConsentRequired --> Approved : the human approves (this call or the session)
  ConsentRequired --> Denied : the human denies
  ConsentRequired --> Expired : the TTL passes with no answer
  Approved --> Executing : the same call_id and args re-issued with a Grant
  Executing --> Done : ToolResult success, output and execution_time_ms
  Executing --> Error : the host tool failed
  Denied --> [*] : a permission denied ToolResult, nothing executes
  Expired --> [*] : a permission denied ToolResult, nothing executes
  Unreachable --> Error : ToolResult success=False, access sidecar unreachable
  Done --> [*]
  Error --> [*]
```

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|
| 1 | Pending tool call | + | #202 builds the host half: a call is decided by a host-owned policy and every decision is audited, so a call now has a policy state before it executes | https://github.com/salvatorebottiglieri/botti-agent/issues/202 |
| 2 | Pending tool call | ~ | #203 replaces the local executor for the four filesystem tools: the call leaves the container as a `Request` and returns as a `Response`, and an absent sidecar becomes an `Error`, never an exception | https://github.com/salvatorebottiglieri/botti-agent/issues/203 |
| 3 | Pending tool call | + | #204 adds the consent states: a `consent_required` answer halts the turn, approval re-issues the exact call, denial and expiry are denials | https://github.com/salvatorebottiglieri/botti-agent/issues/204 |
| 4 | Pending tool call | ~ | #205 runs the deployment the states assume (non-root, read-only rootfs, the socket and token mounted read-only) and writes the model down; no new state, the machine is the one #202–#204 built | https://github.com/salvatorebottiglieri/botti-agent/issues/205 |

## Notes

The records in the inventory have no lifecycle because the feature keeps them
immutable on purpose: the policy is re-read rather than mutated, and an
`AccessRequest`/`AccessResponse` pair is one exchange. The `PendingConsent`
record is the one that looks stateful — it carries an `expires_at` — but its TTL
is a read at answer time, and the transition it gates (`Expired`) belongs to the
pending tool call, which is why only that one has a statechart here.

A `consent_required` answer is `200` on the wire: it is an answer, not a
transport failure. That is what makes the halt a loop event rather than an error,
and it is the reason `Error` in the statechart is reserved for a host tool that
failed or a sidecar that is not there.
