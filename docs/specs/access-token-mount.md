---
feature: access-token-mount
repo: salvatorebottiglieri/botti-agent
branch: feat-216-access-token
tracker: #216
---

# A missing access token must not become a root-owned directory

> Tracker: issue #216.

## Problem Statement

`docker-compose.yml` bind-mounts `${HOME}/.config/cortex/access-token` read-only. When the file does not exist, Docker creates a **root-owned directory** at that path; `cortex-host-access` then fails with `Is a directory`, and the operator has to remove the directory by hand. The README's "start the sidecar first" is a documentation workaround, not a fix.

## Solution

A shape where a missing token is a clear, recoverable error instead of a directory: the host-access mounts move behind a compose profile (so a default `up` never creates the path), an init step creates the token before the mount is used, or both — decided by the implementer against the failure it actually removes, with the README and the compose comment updated so the recovery is mechanical.

## User Stories

1. As the operator, `docker compose up` on a fresh machine never leaves a root-owned path behind.
2. As the operator, if the token is missing I get one clear instruction, not `Is a directory`.
3. As the developer, the sidecar still starts, writes the token with mode 0600, and the container still mounts it read-only.

## Premises

Measured on 2026-12-09 against `origin/develop@46df3ed` by the coordinator.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The token is bind-mounted read-only into the app | `grep -n "access-token" docker-compose.yml` | `:128` `${HOME}/.config/cortex/access-token:/run/cortex/access-token:ro` | Confirmed |
| P2 | The sidecar creates the token on first start with mode 0600 | `grep -n "0o600" src/cortex/hostaccess/__main__.py` and `grep -n "O_CREAT" src/cortex/hostaccess/__main__.py` | `:92` docstring "creating it (mode 0600) when the file is missing"; `:99` `os.open(path, os.O_WRONLY, os.O_CREAT, os.O_EXCL, 0o600)` | Confirmed |
| P3 | The documented workaround is "start the sidecar first" | `grep -n "creates .config/cortex/access-token" README.md` | `README.md:119` says the sidecar creates it on first start | Confirmed |
| P4 | Docker creates a directory for a missing bind-mount source | Docker's documented behaviour for a non-existent bind source (created as a directory owned by root) | matches the failure the issue reports | Confirmed |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the issue is the design; the spec transcribes it and falsifies its premises |
| 2 · Product review | skip | no UI |
| 3 · System architecture | run | the change moves an operational contract (which `up` starts what) and, if a profile is chosen, how the container sees the socket and token |
| 4 · Tickets | run | the fix may split into the compose shape and the operator recovery path |
| 5 · Program design | run | a compose profile plus an init path introduces control flow and a new contract |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

Model skipped — no new entity or state machine: an operational shape for an existing file and mount.

## System Architecture

### The failure, measured (not documented)

A bind mount whose source does not exist is created by the daemon as an empty **directory**. Measured
in this session's sandbox with the repo's own mount expression and no source on the host:

```console
$ ls -ld $HOME/.config/cortex/access-token   # before
ls: cannot access '.../access-token': No such file or directory
$ docker compose up probe                    # a busybox with the same bind mount
probe  | drwxr-xr-x  2 root root 4096 /run/cortex/access-token   # inside the container
$ ls -ld $HOME/.config/cortex/access-token   # after: a directory, not a file
$ uv run python -c 'from cortex.hostaccess.__main__ import _read_or_create_token; …'
IsADirectoryError: [Errno 21] Is a directory: '.../access-token'
```

The sandbox's daemon maps container root onto the invoking user, so here the directory is owned by
that user; on a rootful daemon it is `root:root` (P4, and the report in #216). Either way the
artifact is the same and the sidecar exits 1 before serving. The second mount of the same pair,
`${XDG_RUNTIME_DIR:-/run/user/1000}/cortex`, has the identical failure: the created directory is a
directory where one belongs, but root-owned where the sidecar (which binds the socket inside it)
must write.

### The shape

One new **one-shot** service, `access-paths`, and one new script, `docker/access-paths.sh`, that it
runs as root (`user: "0:0"`, `restart: "no"`) before the app starts. It holds two host directories
read-write for the length of its run and nothing else:

| Service | Mounts | Runs as | Purpose |
|---|---|---|---|
| `access-paths` (new, one-shot) | `${HOME}/.config/cortex` → `/config` rw; `${XDG_RUNTIME_DIR:-/run/user/1000}/cortex` → `/run/cortex` rw; `./docker/access-paths.sh` → `/access-paths.sh` ro | root, then exits | hand both paths to the app user and put a real token file where Docker would put a directory |
| `cortex` (unchanged mounts) | the same two paths, **read-only** | the host user | never creates, never writes: it only sees what the one-shot prepared |

`cortex` gains `depends_on: access-paths: condition: service_completed_successfully`, the condition
`mosquitto-config` and `safety-store` already use.

### Contract of the one-shot (its postconditions, not its implementation)

```text
access-paths <config-dir> <runtime-dir>          # host paths, mounted at /config and /run/cortex
  Effect:  /config and /run/cortex exist and are owned by UID:GID (mkdir -p, then chown)
           (an empty directory left at the token path by an earlier `up` is removed first)
           /config/access-token is a regular file, mode 0600, owner UID:GID, non-empty
  Keeps:   a non-empty token file's bytes (a running sidecar and the app must keep agreeing);
           repairs its mode/owner; replaces a missing or empty one through a scratch file
           renamed into place with no-clobber, so a half-written token is never the state
  Refuses: a directory at the token path that is not empty — exits 1 naming the path, deletes nothing
  Exit:    0 — the paths are ready; ≠0 — the app must not start (compose holds it back)
  Twice:   the same result (L-012): the second run changes nothing that is already correct
```

### Data model

The two host paths the deployment touches; no new stored entity.

| Path | Owner / mode | Who writes | Who reads |
|---|---|---|---|
| `~/.config/cortex/access-token` | app uid, 0600 | the one-shot on a fresh machine, the sidecar otherwise (`_read_or_create_token`, `O_EXCL`) — whoever starts first | the sidecar (bearer token), the app (`read_token`, read-only mount) |
| `${XDG_RUNTIME_DIR:-/run/user/1000}/cortex` | app uid | the one-shot (mkdir/chown), the sidecar (`mkdir -p` for the socket) | the app, read-only (`/run/cortex`) |
| `~/.config/cortex/access-policy.yaml` | — | the operator | the sidecar only; **never mounted into the app** (ADR-0027) |

The one-shot mounts the *directory* that holds the policy, because the token file it must create
lives in it. That is a deliberate, narrow widening: the directory reaches a container we ship that
runs one script and exits — never the long-running app. The invariant below pins the narrowing.

### System invariants

| Invariant (law) | Negation → test | Verified in |
|---|---|---|
| After the one-shot runs, the token path is a regular file, non-empty, mode 0600 | the path is a directory, empty, or mode 0644 | `tests/unit/test_access_paths_init.py::test_the_init_leaves_a_token_file_mode_0600` |
| An empty directory at the token path is replaced by the file; a non-empty one is never deleted | the artifact survives, or the contents are lost, or the init exits 0 over a non-empty directory | `tests/unit/test_access_paths_init.py::test_an_empty_directory_is_replaced_by_the_file` and `::test_a_directory_with_content_is_left_alone` |
| A second run keeps the token byte-for-byte (a re-run never rotates a live secret) | the second run rewrites the file | `tests/unit/test_access_paths_init.py::test_a_second_run_keeps_the_token` |
| An existing token keeps its bytes but its mode and owner are repaired to 0600 / `UID_ARG`; an empty token file is a write that died and is replaced (the one instant it is not, see the residual below) | a 0644 token stays 0644, or an empty token survives the run | `tests/unit/test_access_paths_init.py::test_an_existing_token_is_repaired_not_rotated` and `::test_an_empty_token_file_is_replaced` |
| An interrupted run never leaves a half-written token: the token path is absent or complete, and the next run converges without a manual cleanup | a kill mid-write leaves a truncated token in place | `tests/unit/test_access_paths_init.py::test_an_interrupted_run_never_leaves_a_half_written_token` |
| The token the one-shot writes is the token the sidecar reads without regenerating it (one contract, two generators) | `_read_or_create_token` rewrites or rejects it | `tests/unit/test_access_paths_init.py::test_the_sidecar_reads_the_init_token` |
| The app starts only after the one-shot completed successfully, and the one-shot is not long-running | no `depends_on` edge, or a restart policy other than `"no"`, or a profile that hides the init | `tests/unit/test_docker_hygiene.py::test_the_access_paths_are_prepared_before_the_app_starts` |
| The app's two host mounts stay read-only and the config directory is mounted into no long-running service | the app gets a writable mount, or a second service mounts `~/.config/cortex` | `tests/unit/test_docker_hygiene.py::test_the_sidecar_socket_and_token_are_mounted_read_only` and `::test_the_policy_never_enters_the_app` |

The last row is the old `test_the_policy_never_enters_the_container` narrowed to what ADR-0027
always meant: the policy never enters the **app**; the rule becomes "only the token one-shot, and it
must be one-shot". A second long-running service, or an init that stops being one-shot, turns it
red.

### Architecture notes

- **No compose profile.** A service cannot conditionally mount, so a profile for the host-access
  mounts needs a second, duplicated `cortex` definition plus a new operator command
  (`--profile access up`) — and it removes the root-owned directory only for the operator who never
  enables access, while the operator who does enable it meets the same bug. The one-shot removes it
  for both; the full argument, with `create_host_path: false` as the other rejected shape, is
  ADR-0029 § Alternatives rejected.
- **Two token generators, one contract.** The sidecar keeps creating the token on a host-only install,
  the one-shot creates it on a fresh `up`; both must produce "a non-empty, whitespace-free random
  string" and both must keep an existing file. The round-trip test is the contract.
- **Recovery is one instruction**: `docker compose up`. It re-runs the one-shot, which removes the
  empty directory an earlier `up` left. A non-empty directory is the one case that needs a human, and
  the error names the path — container and host form — says it was left alone, and gives the one
  command to run after removing it.
- **One documented residual, not a coded race.** The sidecar creates its token with
  `O_CREAT|O_EXCL` and then writes it, so for the few microseconds between the two the file is empty.
  A one-shot starting in exactly that instant treats the empty file as broken, replaces it, and the
  sidecar goes on serving the token it holds in memory: every call answers 401 until the sidecar
  restarts, once. Closing the window needs a lock the sidecar does not take or a grace-period sleep
  in the one-shot; one restart, only when both start in the same instant, is cheaper than both.

## Tickets

Two sub-issues of #216, native blocking edge on the tracker. One PR: the second slice is the
wiring of the first, and a compose file reviewed without the script it runs says nothing.

- #225 — A one-shot prepares the host access paths before the app starts (no blockers)
- #226 — The app waits for the access paths, and the docs stop saying "start the sidecar first" (blocked by #225)

## Delivery

One PR for both tickets: the second is the wiring of the first, and a compose file reviewed without
the script it runs says nothing.

- #225 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/228 · Model: n/a — no new entity or state machine (the spec's `## Model` skip) · Mutation: access-token-mount-216-mutation-r2
- #226 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/228 · Model: n/a — no new entity or state machine (the spec's `## Model` skip) · Mutation: n/a — the deployment laws it adds are pinned by access-token-mount-216-mutation-r2 (M0 control, M6 the ordering edge)
