---
feature: host-access-sidecar
repo: salvatorebottiglieri/botti-agent
branch: feat-120-host-access-sidecar
tracker: #120
---

# Host access sidecar — policy-gated file and shell access

> Tracker: issue #120. The issue carries the design (topology B, policy on the host, consent as a loop halt, IPC contract); this file transcribes it into the workflow's spec so the harness can judge the phases.

## Problem Statement

Cortex runs in Docker and cannot reach the user's real folders: the container mounts only named volumes and read-only static assets, while `file_read`/`file_write`/`grep`/`shell` resolve paths against the container filesystem and run as root. The claimed "sandboxed, configurable allowed paths / restricted shell" is not implemented, so the choice is isolation from the user's data or unbounded host access — and file content is untrusted input.

## Solution

A host access sidecar with policy and consent. The Dockerized Cortex keeps running the LLM loop; the four filesystem tools execute on the host through a small dedicated process running with the user's identity that enforces a deny-by-default policy: allowlisted roots (`path`, `read_only`), a shell command allowlist, and human consent (through the existing `ask_user` channel) for anything outside the policy. The policy's source of truth lives on the host, never in the container.

## User Stories

1. As the developer, Cortex in Docker reads and writes my declared project roots, so it can act as a coding agent on real folders.
2. As the user, there is zero file and shell access by default; every root I grant is explicit in a host-side policy file.
3. As the user, a read-only root is read-only even when the model asks for a write.
4. As the user, a shell command outside the allowlist needs my explicit approval in the chat before it runs, and the approval covers only that exact command or path.
5. As the developer, a sidecar that is down degrades tool calls into errors and never crashes the chat.
6. As the user, path escapes through symlinks or `..` are denied even when a parent is allowed.
7. As the developer, the five tool definitions and the loop events stay the same: the topology change is invisible to the reasoner, the loop and the trace.
8. As the user, I get a host-side audit trail of what executed and why it was allowed.

## Premises

Measured on 2026-12-09 against `origin/develop@aa2fa54` by the coordinator, reading the named files.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | Production wires the meta tools to `DefaultToolExecutor` with no path root and no allowlist | `grep -n "DefaultToolExecutor" src/cortex/main.py` | `main.py:270` import, `main.py:281` `base_executor: ToolExecutor = DefaultToolExecutor(registry=tool_registry)` | Confirmed |
| P2 | `shell` spawns an unrestricted shell | `grep -rn "create_subprocess_shell" src/cortex/tools/meta/shell.py` | `shell.py:208`: `process = await asyncio.create_subprocess_shell(` | Confirmed |
| P3 | The container has no host data mounted: only a shared mosquitto config, read-only static assets and the safety store | `sed -n '/^  cortex:/,/^  [a-z-]*:$/p' docker-compose.yml` | volumes: `mosquitto_config`, `./src/cortex/api/static:ro`, `${HOME}/.local/share/cortex:/var/lib/cortex/safety` | Confirmed |
| P4 | The executor seam the sidecar replaces is small: one `ToolExecutor` ABC with a single `execute` method | `grep -n "class ToolExecutor\|async def execute" src/cortex/tools/interfaces.py src/cortex/tools/executor.py` | `interfaces.py:239` `class ToolExecutor(ABC)`, `:248` `async def execute(...)`; `executor.py:66` `class DefaultToolExecutor(ToolExecutor)` | Confirmed |
| P5 | `ask_user` exists as a tool and is the chat's consent channel (ADR-0018) | `ls src/cortex/tools/meta/` and `docs/adr/0018-ask-user-tool-and-token-streaming.md` | `ask_user.py` present; ADR-0018 documents the ask-user tool and token streaming | Confirmed |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the published issue #120 is the design; the spec transcribes it and falsifies its premises above |
| 2 · Product review | skip | no new UI surface: consent reuses the existing `ask_user` chat channel |
| 3 · System architecture | run | new host-side component, a wire contract (IPC envelope), a host-owned policy file, and a security boundary between container and host |
| 4 · Tickets | run | the issue is too large for one PR: split into tracer-bullet tickets with blocking edges |
| 5 · Program design | run | new process, new signatures, a control-flow halt in the loop |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino ad esaurirle" and "ogni agente deve usare il workflow ovviamente".

## Model

```mermaid
flowchart TD
    A[AgentLoop: tool call] --> B[SidecarToolExecutor in container]
    B -->|envelope over Unix socket| C[Host access sidecar]
    C --> D{Policy: root allowlisted?}
    D -->|yes, read or allowed write| E[Execute on host]
    D -->|no| F{Consent required?}
    F -->|user approves exact call| E
    F -->|user denies| G[denied: permission denied tool result]
    E --> H[ok: output + execution_time_ms]
    C -->|unreachable| I[error: access sidecar unreachable]
    A --> J[ConsentRequestedEvent, turn paused]
    J --> F
```

### Lifecycle inventory

| Entity | States | Triggered by |
|---|---|---|
| Pending tool call | policy-allowed → executing → done · consent-required → (approved → executing · denied → denied) · sidecar-unreachable → error | an executor request with no policy decision |

### Sequence — an out-of-policy call becomes a consent halt

```mermaid
sequenceDiagram
    participant L as AgentLoop
    participant C as SidecarToolExecutor (container)
    participant S as Host access sidecar
    participant U as User (chat UI)

    L->>C: execute(shell "rm -rf /tmp/x", session_id)
    C->>S: POST /v1/execute {tool, call_id, args, consent: null}
    S->>S: policy: not in shell_allowlist
    S-->>C: 200 {status: "consent_required", reason}
    C-->>L: ToolResult(success=False, control="consent_required")
    L->>U: ConsentRequestedEvent (approve / deny / approve for this session)
    Note over L: the turn halts, nothing of that round is persisted
    U->>L: "approve"
    L->>C: resolve_consent(session_id, approve)
    C->>S: POST /v1/execute {same call_id, consent: {scope, call_id}}
    S->>S: consent names this call: execute
    S-->>C: 200 {status: "ok", output}
    C-->>L: ToolResult(success=True, output)
    L->>L: persist the call and its result, continue the loop
```

## System Architecture

### Boundary decision — three homes, one law each (ADR-0022, ADR-0023, ADR-0027)

The trust boundary is a **code boundary**, and the module map pays for it: the container and the
host sidecar are two processes, so the pieces they share cannot be the pieces either one owns.

| Home | What it holds | Why there |
|---|---|---|
| `cortex.shared.access` | The wire vocabulary: `AccessRequest`, `AccessResponse`, `AccessStatus`, `ConsentGrant`, `ConsentScope`, `ConsentDecision`, `PROTOCOL_VERSION`, `ACCESS_TOOLS`, `CONSENT_CONTROL` | Both processes speak it and neither owns it. `shared` is the bottom layer and imports no module (Law 6), so the wire cannot smuggle the policy into the container |
| `cortex.tools.access_client` | `SidecarToolExecutor` — the container's `ToolExecutor`: envelope out, `ToolResult` in, pending consent remembered | It replaces `DefaultToolExecutor` at a seam the loop already has; `tools` is a primitives module and the container-side executor is container code. Published through the tools door (`cortex.tools`), protected like every other tools implementation |
| `cortex.hostaccess` | The host process: `policy` (load, canonicalise, decide), `service` (policy → consent → execute → audit), `audit` (JSONL), `server` (FastAPI on a Unix socket), `__main__` (`cortex-host-access`) | It runs with the user's identity and holds the policy. It is a **separate deployable**, not part of the container's graph |

The boundary is enforced, not documented:

- `cortex.hostaccess` gets its own group in the `layers` contract, 6 of 10: above the primitives
  it executes with (`tools`) and below the container's modules (`services` is 5, `hostaccess` 6,
  `sessions`… 7), so nothing below can reach up into it.
- A `forbidden` contract stops the composition root from wiring it: `cortex.api`, `cortex.agentic`,
  `cortex.cli`, `cortex.eval`, `cortex.execution`, `cortex.interaction`, `cortex.main`,
  `cortex.services`, `cortex.tools`, `cortex.trace` may not import `cortex.hostaccess`. The layers check alone would not catch `main`/`cli`, which sit *above* the
  modules group.
- A `protected` contract makes `cortex.hostaccess.{policy,service,audit,server,__main__}` private to
  the module (`allowed_importers`: `cortex.hostaccess`, `cortex.main`, `cortex.cli`), the same shape
  every other module uses.
- `tests/unit/test_access_boundary.py` proves the runtime fact behind both contracts: importing the
  container's tool surface does not put `cortex.hostaccess` in `sys.modules`, and the client module
  names no policy, token or audit path.

The control violation is proven red before the contracts are kept: a scratch
`from cortex.hostaccess.policy import load_policy` inside `cortex/tools/access_client.py`
must turn `uv run lint-imports` red (both the layers and the forbidden contract), then be
discarded.

### Endpoint contracts — IPC (Unix socket, 127.0.0.1 TCP fallback)

```text
POST /v1/execute        (Authorization: Bearer <install token>)
  Request:  { "version": 1, "session_id": "<uuid>", "tool": "file_read"|"file_write"|"grep"|"shell",
              "call_id": "<string>", "args": { …tool arguments… },
              "consent": {"scope": "call"|"session", "call_id": "<string>"} | null }
  Response: { "status": "ok"|"denied"|"consent_required"|"error",
              "output": string|null, "execution_time_ms": number|null, "reason": string|null }
  HTTP:     401 — missing or wrong bearer token
            422 — unknown tool, malformed envelope, unknown protocol version
            503 — the policy file is missing or unreadable (fail closed: nothing executes)
            200 — every policy outcome, including `denied` and `consent_required`

GET  /v1/health         (no token: it carries no data)
  Response: { "status": "ok" }
```

`denied` and `consent_required` are **200** on purpose: they are answers, not transport failures,
and the container must tell them apart from `error` (a broken sidecar) to decide between a tool
error and a loop halt.

### Data model

Host-owned policy file — `~/.config/cortex/access-policy.yaml`.

```yaml
version: 1
roots:                          # deny by default: an empty list allows nothing
  - path: /home/u/proj          # read + write
  - path: /home/u/notes
  - path: /home/u/Documents
    read_only: true             # read-only grant: no write reaches it, consent notwithstanding
shell_allowlist: [git, ls, cat, head, tail, grep, find, rg, ruff, mypy]
shell_exec: [python3, pytest]          # programs that run other code: every call asks a human
require_consent: [write, shell-other]   # categories gated behind ask_user; `delete` also accepted
```

| Artifact | Path (host) | Shape |
|---|---|---|
| Policy (source of truth) | `~/.config/cortex/access-policy.yaml` | the YAML above; loaded per request so an edit applies without a restart and an unreadable file fails closed |
| Install token | `~/.config/cortex/access-token` | 32 random bytes, hex, mode 0600; created on first start if absent; mounted into the container read-only |
| Audit trail | `~/.local/state/cortex/access-audit.jsonl` (`$XDG_STATE_HOME` when set) — deliberately **outside** `~/.local/share/cortex`, which the container mounts read-write as the safety store: the untrusted side must not be able to rewrite its own evidence | one JSON object per line: `ts`, `session_id`, `tool`, `target` (canonical path or the exact command), `decision` (`allowed-by-policy` / `consented` / `denied` / `consent-required` / `error`), `reason` |
| Consent grants | sidecar memory, per `session_id` | `(session_id, tool, canonical target)` → granted; `scope: "call"` is honoured once, `scope: "session"` until the sidecar restarts. No Cortex table |

### Module map and edges

| Consumer | Becomes | Direction |
|---|---|---|
| `main` | builds the container executor through the tools door (`cortex.tools`) and the new `cortex.config.access` slice; imports no host module | down |
| `tools` | gains `access_client` (protected); `tools.interfaces.ToolCall` gains an optional `session_id` | internal |
| `agentic` | gains `consent` (`ConsentGate` protocol, pending consent) and `shared.loop_events.ConsentRequestedEvent` | down to `tools`, `shared` |
| `hostaccess` (new) | imports `cortex.shared.access` and the tools door (`cortex.tools`) to execute `FileReadTool`/`FileWriteTool`/`GrepTool`/`ShellTool` on the host | down |
| `api` | the SSE adapter gains one case for `consent_requested` | down |

No new database table and no new dependency: the sidecar uses `fastapi`/`uvicorn` (already
dependencies, the same server the API uses) and `httpx` (already a dependency) on the client.

### System invariants

| Invariant (law) | Negation → test | Verified in |
|---|---|---|
| **L1** — nothing executes outside an allowed root: a canonicalised path that is not inside a root is denied | a read of `/etc/passwd` returns `denied`; a `..` escape and a symlink inside a root pointing outside return `denied`; a relative path is denied | `tests/unit/hostaccess/test_policy.py::test_a_path_outside_every_root_is_denied`, `::test_a_dotdot_escape_is_denied`, `::test_symlink_escape_is_denied`, `::test_a_relative_path_is_denied` |
| **L2** — a read-only root never receives a write, consent notwithstanding | `file_write` into a `read_only: true` root with `consent={"scope": "session"}` still returns `denied` | `tests/unit/hostaccess/test_policy.py::test_read_only_root_refuses_a_write_even_with_consent` |
| **L3** — a shell command outside the allowlist executes only after an explicit approval of that exact command | `rm -rf …` without consent → `consent_required`; approving `ls -la` then sending `rm -rf …` → still `consent_required`; a compound command whose first program IS allowlisted (`cat a && rm -rf b`) is never `ok` | `tests/unit/hostaccess/test_service.py::test_consent_covers_only_the_exact_command`, `::test_a_compound_command_with_an_allowlisted_head_asks_for_consent` |
| **L4** — consent authorises only the call it names | an envelope with `consent.call_id` different from its `call_id` returns `denied` and nothing runs; a `scope: call` grant is not remembered, a `scope: session` grant covers the same command and no other session | `tests/unit/hostaccess/test_service.py::test_stale_consent_is_denied_and_nothing_executes`, `::test_a_call_grant_is_not_remembered`, `::test_a_session_grant_does_not_cover_another_session` |
| **L5** — an unreachable sidecar degrades to a failed `ToolResult`, never an exception out of the loop | the client against a dead socket returns `success=False, error="access sidecar unreachable"`; the loop still answers | `tests/unit/test_access_client.py::test_a_dead_socket_is_an_error_result`, `tests/unit/agentic/test_loop_consent.py::test_sidecar_down_does_not_halt_the_turn` |
| **L6** — the container never holds host path authority: no container module imports the host sidecar, and the client names no policy, token or audit path | `cortex.hostaccess` in `sys.modules` after importing the container's tool surface; `access-policy`/`access-token`/`access-audit` in `cortex/tools/access_client.py`; `uv run lint-imports` red on a scratch import of `cortex.hostaccess` from `cortex.tools` | `tests/unit/test_access_boundary.py::test_the_container_never_imports_the_host_side`, `::test_the_client_names_no_host_path`; `pyproject.toml` `forbidden` contract |
| **L7** — a pending consent halts the turn and nothing of that round executes; the turn resumes only with approve (the same call re-executed) or deny (a permission-denied result), and an expired approval is a denial too | no tool executes while the consent is pending; deny returns `success=False` with `permission denied` and the host sees no executing call; an expired approval answers `permission denied: the approval expired` and persists no tool round | `tests/unit/agentic/test_loop_consent.py::test_consent_halts_the_turn_without_executing`, `::test_approve_re_executes_the_same_call`, `::test_deny_persists_a_permission_denied_result`, `::test_an_expired_pending_is_a_denial_without_a_tool_round` |
| **L8** — the five tool definitions and the loop event vocabulary are unchanged: the topology swap lives below the executor seam, and the loop's vocabulary gains one event (`consent_requested`) | a tool missing from the registry the reasoner sees, or an existing event renamed | `tests/unit/test_main_wiring.py::test_host_access_keeps_the_five_tool_definitions`, `tests/unit/agentic/test_loop_events.py::test_the_loop_event_vocabulary` |
| **L9** — every policy decision lands in the host-side audit trail, with the canonical target and the reason, and the trail lives outside every mount the container has | an executed call with no audit line, or a line without `decision`/`target`; or the trail under a compose bind mount, which the untrusted side could rewrite | `tests/unit/hostaccess/test_audit.py::test_every_decision_is_recorded`, `tests/unit/hostaccess/test_service.py::test_every_decision_lands_in_the_audit_trail`, `tests/unit/test_docker_hygiene.py::test_no_mount_reaches_the_audit_trail` |
| **L10** — the allowlist authorises one *simple* command and nothing more: a command carrying a live metacharacter (chaining, pipe, substitution, redirect) is never `ok` without consent, whichever program it starts with | `cat notes.txt && rm -rf /tmp/x` with `cat` allowlisted answers `consent_required`, not `ok`; so do `ls ; id`, a backtick substitution, `ls $(id)` and `ls > f`, while a quoted pipe inside an argument (a `grep` pattern) stays a simple command | `tests/unit/hostaccess/test_policy.py::test_a_compound_command_is_never_authorised_by_its_first_program`, `::test_a_quoted_metacharacter_is_an_argument_not_a_compound_command` |
| **L11** — a program that runs other code is never allowed silently: a command whose program is on `shell_exec` answers `consent_required` (category `shell-exec`) even when the same program is on `shell_allowlist`, and a compound command headed by one stays `shell-other` | `python3 -c 'import os'` and `pytest` with `python3`/`pytest` allowlisted answer `consent_required`, nothing executes, and removing the program from `shell_exec` is the only way back to `ok`; `/usr/bin/python3 -c x` matches by basename; `python3 -c x ; id` stays `shell-other` | `tests/unit/hostaccess/test_policy.py::test_a_shell_exec_program_needs_consent_despite_the_allowlist`, `::test_a_program_in_both_lists_is_never_silently_allowed`, `::test_a_shell_exec_program_is_recognised_by_its_basename`, `::test_a_compound_command_headed_by_a_shell_exec_program_is_shell_other`; `tests/unit/hostaccess/test_service.py::test_a_shell_exec_command_asks_for_consent` |

### Architecture notes

- **No new table, no new dependency, no new LLM surface.** The sidecar imports no LLM client; the
  only secret it holds is the bearer token it shares with the container.
- **The endpoint is local-only by construction.** A Unix socket first, TCP bound to `127.0.0.1`
  only. Docker mounts the socket and the token read-only; the policy is never mounted.
- **Deny by default at every level**: no policy file → the sidecar starts and answers 503 (fail
  closed); no root → every path denied; a shell program not allowlisted → consent or denial.
- **What `shell_allowlist` is, and is not.** The sidecar runs with the user's identity and adds no OS
  confinement (see `## Out of Scope`), so allowlisting a program is an explicit grant to run it,
  arguments included: an allowlisted `cat` reads what the user can read, and no root confines it.
  The roots constrain the *paths the tools receive* (`file_read`, `grep`, `file_write`, a shell
  `working_dir`); they cannot constrain what a granted program does with its arguments. The
  allowlist is therefore the owner's list of programs they are happy to run unattended, and
  `require_consent` is what keeps everything else behind a human.
- **What `shell_exec` is, and is not.** A program whose arguments (or whose workspace) *are* the
  code — `python3`, `pytest`, `node`, `make` — escapes the token rule entirely: the first token is
  allowlistable and the payload is somewhere else. Listing one in `shell_exec` makes every call of
  it the `shell-exec` question, allowlisted or not (L11, ADR-0033). It is a program-level switch,
  so it cannot tell `git status` from `git -c core.pager=sh log`; that residual is why the intended
  list is the interpreters and the test runner, not every program with an escape hatch.
- **`TOOLS_ALLOW` stays the container's switch** for which tools are registered; `ACCESS_ENABLED`
  decides whether the four filesystem tools execute on the host or (as today) locally. Both off by
  default mutations of the previous behaviour: the default `ACCESS_ENABLED=false` keeps the current
  wiring, so this feature cannot regress a deployment that does not configure it.

## Out of Scope

- **OS confinement.** The sidecar runs with the user's identity and confines nothing: no seccomp,
  no namespaces, no `bwrap`/`nsjail`, no dropped capabilities, no per-call container. An approved
  `shell` call is the user's own shell. If executing untrusted code ever becomes the goal, that is a
  different design (per-call sandboxing), not a bigger policy file — ADR-0027 §8, ADR-0033.
- **Argument-level policy.** `shell_allowlist` and `shell_exec` name programs, not invocations, so
  `git -c core.pager=sh log` is silent whenever `git` is allowlisted and `git` is not on
  `shell_exec`. The residual is recorded rather than closed (ADR-0033).
- **Resource limits and network policy.** No rlimits, no cgroups, no egress filtering: a child that
  forks, sleeps or dials out is bounded by the call timeout only.
- **A policy CLI or UI.** The file is hand-edited, read per request, and an unreadable one fails
  closed.
- **A shell gate on a minion device.** Minions publish sensor readings; no tool call reaches them.

## Tickets

A linear chain: the host half first, then the container's executor, then the consent halt, then the
runtime and the record. Sub-issues of #120, native blocking edges set on the tracker.

- #202 — Host access core: the wire vocabulary, the host policy and the sidecar that answers a read (no blockers)
- #203 — Container side: `SidecarToolExecutor`, its settings slice and the production wiring (blocked by #202)
- #204 — Consent as a loop halt: `consent_requested`, the gate, approve/deny resume (blocked by #203)
- #205 — Docker hygiene, the host runtime, the ADR and the docs (blocked by #204)

## Delivery

One PR for the four tickets: the chain is linear and one security boundary is easier to review whole than in four slices. Every row names the same PR.

- #202 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/212 · Model: docs/models/host-access-sidecar.md · Mutation: host-access-sidecar-202-mutation-r2
- #203 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/212 · Model: docs/models/host-access-sidecar.md · Mutation: n/a — the laws this client implements are pinned by host-access-sidecar-202-mutation-r2 (L1, L2, L3, L4, L9, L10) and host-access-sidecar-204-mutation-r2 (L5, L7, L8), and the seam itself by the wiring tests
- #204 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/212 · Model: docs/models/host-access-sidecar.md · Mutation: host-access-sidecar-204-mutation-r2
- #205 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/212 · Model: docs/models/host-access-sidecar.md · Mutation: host-access-sidecar-205-mutation

Follow-up, a separate PR: **#215** — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/243 · ADR: [`0033`](../adr/0033-shell-exec-list.md) · Model: n/a — a new policy key and its law (L11), no new entity or state machine · Mutation: n/a — the rule is pinned by the four `shell_exec` policy tests and one service test named in L11

## Program Design

_See `docs/design/host-access-sidecar.md` — the design file on the branch; the ticket bodies carry
the per-ticket extract._
