# ADR-0029: The host access paths are prepared by a one-shot, not by a compose profile

## Status

Accepted (2026-12-09), owner in chat — "voglio che tu faccia da orchestratore
automatico dove possibile ... le issue attualmente aperte fino ad esaurirle",
with the choice delegated explicitly by issue #216 § Solution: "a compose profile
for the host-access mounts ..., an init step ..., or both — decided by the
implementer against the failure it actually removes, with the README and the
compose comment updated so the recovery is mechanical."

Implemented by #225 (`docker/access-paths.sh`, its tests) and #226 (the compose
wiring, the hygiene invariants, this record and the docs). Spec:
[`docs/specs/access-token-mount.md`](../specs/access-token-mount.md). Design:
[`docs/design/access-token-mount.md`](../design/access-token-mount.md).

## Context

Since ADR-0027 the app bind-mounts two host paths read-only: the sidecar's socket
directory (`${XDG_RUNTIME_DIR:-/run/user/1000}/cortex`) and the bearer token file
(`${HOME}/.config/cortex/access-token`). Docker creates a missing bind source as
an empty **directory**; for the token file that is the #216 failure — the sidecar
cannot create its token there, and the README's "start the sidecar before the
first `up`" asked every operator to perform a step in the right order. The
measured failure and the shape are in
[`docs/specs/access-token-mount.md`](../specs/access-token-mount.md) § System
Architecture.

The constraint that decides the shape: a compose service cannot conditionally
mount. `volumes:` has no condition; `profiles:` selects whole services. So "the
host-access mounts behind a profile" means a second, near-duplicate `cortex`
service and a different `up` command for the operator.

## Decision

A one-shot service, `access-paths`, runs `docker/access-paths.sh` as root before
the app starts, and the app declares it with `depends_on: condition:
service_completed_successfully`. The script hands both host directories over
(`mkdir -p` + `chown` to the app user) and removes an **empty** directory sitting
at the token path — the artifact of an earlier `up`, and the one shape `rmdir`
can remove safely. When no token is there, or the one there is empty, it writes
one — 32 random bytes, hex, mode 0600, owner the app user — to a scratch file and
renames it into place with no-clobber, so a killed run never leaves a half-written
token as the state. On every
run it also repairs the mode and the owner of the token that ends up there: the
secret is never rotated, so a running sidecar and the container keep agreeing. A
directory that holds anything stops the run with a message naming the path, in
its container and host form.

The app's mounts do not change: both stay read-only; the token stays mode 0600;
the policy file still never reaches the app. The default command stays
`docker compose up`.

## Alternatives rejected

- **A compose profile for the host-access mounts.** It needs a second app service
  definition plus `docker compose --profile access up`, and it removes the
  directory only for the operator who never enables host access: the operator who
  does still mounts the missing file and still gets the directory — for exactly
  the person the sidecar exists for, the README step stays necessary.
- **`create_host_path: false` on the two mounts, alone.** It turns the silent
  directory into a failed `up` for everyone: on a fresh machine the default `up`
  would refuse to start until the sidecar had run once. It also moves both mounts
  to long syntax without removing the workaround, which is why it is not used even
  in combination — the one-shot makes the source exist, and the compose
  invariants in `tests/unit/test_docker_hygiene.py` are the regression guard.
- **Both.** The profile adds a command and a duplicated service without removing
  anything the one-shot does not already remove.

## Consequences

- A fresh `up` writes a 0600 token into `~/.config/cortex` even when
  `ACCESS_ENABLED=false`. Unavoidable: the app's mount source must exist, and the
  token is what may occupy the path. The file is created by whichever starts
  first — `docker compose up` or `cortex-host-access` — and read by the other, so
  its format is one contract with two generators, pinned by a round-trip test
  rather than by convention. Mode and owner are repaired on every run, the secret
  is never rotated. One residual is documented rather than coded (the spec's
  Architecture notes): the sidecar's `O_CREAT|O_EXCL` makes the file empty for an
  instant between create and write, and a one-shot starting in exactly that
  instant replaces it — the sidecar then serves the token it holds in memory until
  it is restarted once.
- `~/.config/cortex` (the directory holding the policy) is mounted into one
  trusted, one-shot container and still never into the app. The hygiene test that
  used to say "no service mounts the config directory" now says "only the token
  one-shot, and it must stay one-shot": a second long-running service, or an init
  that gains a restart policy, turns it red.
- The deployment gains a third init service next to `safety-store` and
  `mosquitto-config`, with the same `restart: "no"` + `depends_on` idiom.
- Recovery from a checkout broken by an earlier version is `docker compose up`:
  the one-shot removes the empty directory. A directory with content is the one
  case that needs a human, and the error says so.
- Extends ADR-0027's Decisions 1, 7 and 10 (the deployment half), recorded in
  that record's § Amendments: "the policy is never mounted" now means never into
  the app, the app's two mounts keep their read-only contract, the one-shot is the
  third init service, and the ordering edge is now part of it.
