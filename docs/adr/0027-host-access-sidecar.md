# ADR-0027: Host access sidecar — policy and consent at a process boundary

## Status

Accepted (2026-12-09), owner in issue #120 § Implementation Decisions — "IPC
contract: JSON over a Unix socket (or localhost TCP fallback) with a per-install
bearer token; envelope `{version, session_id, tool, call_id, args}` →
`{status: ok|denied|consent_required|error, output?, execution_time_ms?,
reason?}`; timeouts on both sides." and "Docker hygiene (companion, same ticket
family): `USER` non-root matching the host uid, `cap_drop: ALL`,
`no-new-privileges`, read-only rootfs — reduces the blast radius of the
container itself."

Implemented by #202 (the host half), #203 (the container's executor), #204 (the
consent halt) and #205 (the deployment, this record and the model). Spec:
[`docs/specs/host-access-sidecar.md`](../specs/host-access-sidecar.md).

## Note on the number

This record was written as ADR-0025 and renumbered to 0027 when #122 merged: that work had
already taken 0025 (`0025-datalog-pattern-detectors.md`) and #211 took 0026. Nothing else
changed; every reference in the repo points at this file.

## Context

Cortex runs in Docker, and the four filesystem tools — `file_read`,
`file_write`, `grep`, `shell` — ran **inside** it: paths resolved against the
container's filesystem, `shell` an unrestricted `create_subprocess_shell`, the
container as root. Read-only static assets were the only host data it saw. That
is a false choice: either the agent is isolated from the user's real folders
(useless as a personal coding agent) or it runs host-local with unbounded file
and shell access. The second half is the dangerous one, because file content is
untrusted input — a hostile `README.md` can drive a root shell.

Two earlier decisions made this one possible and pushed it forward. ADR-0021
§3 deferred per-call consent to #120: its `shell` deny-list is a mitigation
that fails open on unknown commands, and it said so. ADR-0018 gave the loop a
halt that already works — `ask_user` returns after its `done` event and a new
turn resumes — so consent does not need a second loop state machine. ADR-0002 is
the event vocabulary that halt extends.

The constraint that shapes everything: the policy cannot live in the container.
The container is the side a prompt injection controls, so a rule enforced there
is a suggestion, and the container cannot even resolve the user's symlinks. The
only component that can be trusted to answer "may this path be written" is one
running with the user's identity, on the host, outside the container's reach.

## Decision

1. **The trust boundary is a process, and the policy lives on its side.** The
   Dockerized Cortex keeps the reasoner, the loop and the trace; the four
   filesystem tools are executed by `cortex-host-access`, a small FastAPI/uvicorn
   process on the host running with the user's identity. The container is
   treated as possibly manipulated: it may be prompt-injected, and it holds no
   host path authority. The policy is
   `~/.config/cortex/access-policy.yaml`, host-owned, hand-edited, and **never
   mounted**; the container receives a socket and a bearer token, nothing else.
2. **Three code homes, one law each (ADR-0022, ADR-0023).** `cortex.shared.access`
   is the wire vocabulary (`AccessRequest`, `AccessResponse`, `AccessStatus`,
   `ConsentGrant`, `ConsentScope`, `ConsentDecision`, `PROTOCOL_VERSION`,
   `ACCESS_TOOLS`, `CONSENT_CONTROL`, `parse_consent_reply`); `shared` imports no
   module, so the envelope cannot smuggle the policy into the container.
   `cortex.tools.access_client` is the container's `ToolExecutor`
   (`SidecarToolExecutor`), published through the tools door and protected like
   every other tools implementation. `cortex.hostaccess` is the host process
   (`policy`, `service`, `audit`, `server`, `__main__`), a separate deployable
   with its own layer group, and a `forbidden` contract keeps every container
   module out of it. These are the doors ADR-0023 made a check, not a convention.
3. **The wire contract is HTTP/1.1 over a Unix socket**, `127.0.0.1` TCP as the
   explicit fallback (`--tcp`), `Authorization: Bearer <install token>` on every
   call that carries data:

   | Request | Answer |
   |---|---|
   | `POST /v1/execute` `{version, session_id, tool, call_id, args, consent?}` | `200` `{status, output?, execution_time_ms?, reason?}` with `status` one of `ok`, `denied`, `consent_required`, `error` |
   | `GET /v1/health` (no token: it carries no data) | `200` `{status: "ok"}` |
   | — | `401` missing or wrong token; `422` unknown tool, malformed envelope or protocol version; `503` the policy file is missing or unreadable |

   `denied` and `consent_required` are `200` on purpose: they are answers, not
   transport failures, and the container must tell them from `error` (a broken
   sidecar) to choose between a tool error and a loop halt. Fail closed: no
   policy file means 503 and nothing executes.
4. **The policy schema is the owner's, and additive-only.** `version` (1),
   `roots: [{path, read_only}]` (deny by default: an empty list allows nothing),
   `shell_allowlist`, `require_consent` with the categories `write`, `delete`,
   `shell-other`. A read-only root refuses a write even with consent: a grant
   cannot widen a grant that was never given. An unknown key is a `PolicyError`,
   so a typo fails closed at the next request instead of quietly widening
   access; the file is re-read per request, so an edit applies without a
   restart.
5. **The allowlist authorises one simple command.** A string carrying a live
   metacharacter (`;` `&` `|` `$` backtick `<` `>` `(` `)` `{` `}` or a newline,
   with the quote rules the shell itself has) is compound and is never allowed by
   the list, whichever program it starts with. `cat notes.txt && rm -rf /tmp/x`
   starts with an allowlisted `cat` and is still two commands: the whole string
   falls to the `shell-other` question, or to a denial when that category is off.
   `delete` gates a destructive program (`rm`, `rmdir`, `shred`, `truncate`) even
   when it is allowlisted.
6. **Consent halts the turn, and the resume re-issues the exact call.** A
   `consent_required` answer arms a `PendingConsent` for the session and returns
   `ToolResult(control="consent_required")`; the loop yields `ConsentRequestedEvent`
   and stops, persisting nothing of that round. The next turn resolves it before
   the reasoner runs: `approve` (or `approve for this session`) re-sends the same
   `call_id` and args with a `ConsentGrant`, and only that round — the assistant
   tool-call message plus its result — is persisted, so the loop continues from a
   real observation. `deny` persists a `permission denied` result and nothing
   runs. An approval that expired (900 s default TTL) is a denial too: the host
   is not called and the tool result says the approval expired. A grant names one
   call — an envelope carrying another call's `call_id` is denied, not honoured —
   and `scope: "session"` is remembered host-side per `(session, tool, canonical
   target)` until the sidecar restarts. There is no new Cortex table: consent
   state is memory on the host.
7. **The endpoints are local-only by construction.** A Unix socket first
   (`$XDG_RUNTIME_DIR/cortex/access.sock`), TCP bound to `127.0.0.1` only. The
   sidecar holds no LLM credential and no network exposure; `/v1/health` needs no
   token because it carries no data. Docker mounts the socket directory and the
   token file **read-only**.
8. **This is policy and consent, not OS confinement.** The sidecar runs with the
   user's identity and adds no sandbox: an allowlisted program runs with the
   user's own authority over everything they can reach, arguments included. The
   roots constrain the paths the tools receive (`file_read`, `grep`, `file_write`
   and a shell `working_dir`); they cannot constrain what a granted program does
   with its arguments. The allowlist is therefore the owner's list of programs
   they are happy to run unattended, and `require_consent` is what keeps
   everything else behind a human. OS-level confinement is explicitly out of
   scope in #120, and the container stays the only OS boundary.
9. **`ACCESS_ENABLED` defaults to off**, and `TOOLS_ALLOW` stays the container's
   switch for which tools are registered. Off, `main.py` wires
   `DefaultToolExecutor` exactly as before; on, the four filesystem tools go to
   the sidecar and a missing token file fails startup loudly rather than turning
   every call into "unreachable". A deployment that does not configure host
   access cannot regress.
10. **The container stops being root.** `USER` is the host uid/gid, passed as
    build args so the bind mounts belong to the same person; `cap_drop: ALL`,
    `no-new-privileges`, a read-only root filesystem with a tmpfs `/tmp` and a
    writable home, and two one-shot init services that hand the root-owned
    volumes (the mosquitto config, the safety store) to that user before the app
    starts. Most of a compromised container's usual escalation comes from a root
    user with capabilities; this is the cheap part of removing it.

## Alternatives rejected

- **Enforce the policy inside the container** (a path root and allowlist on the
  tools, as the old architecture document claimed). The container is the side a
  prompt injection controls, so the rule is advisory; it also cannot resolve the
  user's symlinks, so its canonicalisation would be a guess. A rule the untrusted
  side enforces is not a boundary.
- **Mount the user's roots into the container and keep executing locally.** This
  is the fastest way to let the agent write real projects and the worst of the
  two: the container holds host path authority for exactly the paths that matter,
  with no per-call approval and no host-side audit, and no way to revoke a grant
  without restarting it.
- **Execute on the host over SSH, `docker exec`, or a guest agent.** A shell, a
  daemon or a second remote surface to authenticate and secure, to carry four
  tool calls over a socket the container already has. The socket plus a token is
  the smallest thing that can say "these four tools run over there".
- **Return the consent question as a normal tool result and let the model
  re-issue the call.** The model, not the human, would decide what is retried,
  and a prompt-injected model could re-form the command after the approval — the
  exact failure consent exists to prevent.
- **A second loop state machine for consent.** ADR-0018's halt already suspends a
  turn and resumes it from a new one; reusing it costs one event and one private
  step instead of a parallel state machine to keep in step with the loop.
- **Bare newline-delimited JSON frames instead of HTTP.** Fewer lines in the
  server, but it invents a framing nobody can `curl` and re-implements what httpx
  and uvicorn already ship; the owner's contract is HTTP.
- **Mount the policy read-only "so the container can explain a denial".** The
  response already carries the reason; mounting the file hands the manipulated
  side the map of what is worth asking for.
- **Keep the container root because the mosquitto passwd volume wants it.** A
  one-shot `chown` before the app starts costs one tiny container per boot; the
  alternative is a permanent root process inside the sandbox.
- **An `ignore_imports` entry instead of the `forbidden` contract** (ADR-0022's
  rejected alternative, applied here): an exception list turns the boundary into
  a passing check.

## Consequences

- **A second deployable.** `cortex-host-access` is started by the user, not
  compose; it holds the only secret (the bearer token, created `0600` on first
  start) and it must be running for host access to work. Off by default, so an
  existing deployment sees no change at all; on, the token file must be readable
  or startup fails.
- **The audit trail is host-only**: `~/.local/state/cortex/access-audit.jsonl`
  (`$XDG_STATE_HOME/cortex/` when it is set), one JSON line per decision with the
  canonical target and the reason. It sits in the state directory, not the user
  data directory, because `~/.local/share/cortex` is the safety store that
  Compose bind-mounts read-write at `/var/lib/cortex/safety` (ADR-0021): a trail
  the untrusted container could read, append to, truncate or replace would not be
  the host's evidence. No new
  database table and no new dependency — fastapi, uvicorn and httpx were already
  in the graph, the sidecar imports no LLM client.
- **The loop's vocabulary grows by one event** (`consent_requested`), and a turn
  can now end waiting for a human. The cost is that the halted round is re-issued
  rather than partially persisted: no placeholder tool result, which is also what
  keeps the provider's one-result-per-call rule intact.
- **The laws are tested, not documented only**: a path escape, a symlink out of a
  root, a write into a read-only root, a compound command behind an allowlisted
  head, a stale consent, a dead socket and the never-imported host module each
  have a failing-capable test (`tests/unit/hostaccess/`,
  `tests/unit/test_access_client.py`, `tests/unit/agentic/test_loop_consent.py`,
  `tests/unit/test_access_boundary.py`).
- **An operator-visible deployment change**: the app's uid now matches the host
  user and the root filesystem is read-only. What it must write is explicit — the
  safety store, the mosquitto config volume, `/tmp` and its home — and the
  compose file says so. `docker compose config` stays valid.
- **What this does not buy.** No OS confinement: an approval or an allowlisted
  program is the user's own authority, extended to a program chosen by a model.
  If executing untrusted code ever becomes the goal, that is a different design
  (per-call OS sandboxing), not a bigger policy file.
- **The policy has no CLI or UI in v1.** Hand-edited YAML, versioned additively,
  validated per request; a typo is a `PolicyError`, not a wider grant.

## Amendments

Append-only: the records below stand as accepted. This section names the
statements this work extends, instead of editing them in place.

- **ADR-0022 §1** — "Nine groups, `shared` at the bottom" is now **ten**
  groups: `hostaccess` is a group of its own at 6 (above the `tools` it drives,
  below `services`), because the host process is a separate deployable and no
  container module may import it. The order is carried by
  `docs/specs/architecture.md` § The enforced order and by the `layers`
  contract in `pyproject.toml`.
- **ADR-0023 §3** — "One `protected` contract per module, `memory`, `rules`,
  `tools`, `goals` and `trace`" is now **six** modules: `hostaccess` joins
  them, with `policy`, `service`, `audit`, `server` and `__main__` as its
  protected submodules. The measurement in that record ("five per-module
  `protected`", ten contracts kept) is extended accordingly: twelve contracts
  kept today.
- **ADR-0018 § Event vocabulary (current)** — the list `thinking`, `text`,
  `tool_start`, `tool_done`, `ask_user`, `done`, `error` is extended by
  `consent_requested` (#204), the halt that waits for a human's decision on a
  host call. The `run_chat` drain accumulates its question as the turn's
  message, exactly as it already did for `ask_user`; `trace` capture and
  audit know the event too (#204, #205).
- **Decision 7 and Decision 10, extended by [ADR-0029](0029-access-paths-init.md)** —
  the app's two host access mounts stay read-only (the mount contract of
  Decision 7 for the app is unchanged), but the directory that holds the token
  is now also mounted **read-write** into one one-shot `access-paths`
  container. It hands that directory and the socket directory to the host user
  and creates the token (mode 0600) before the app starts, so a missing bind
  source is never left as a root-owned directory (the #216 failure). "Two
  one-shot init services" in Decision 10 is **three**. The policy still never
  reaches the app: the widening is one container that runs a shipped script and
  exits, pinned one-shot by
  `tests/unit/test_docker_hygiene.py::test_the_policy_never_enters_the_app`.
  The README's "start the sidecar before the first `up`" step is gone.
