# Program Design — a missing access token must not become a directory (#216)

_CLASSIFY: a deployment shape change — one new one-shot service, one new shell script, no Python
surface except the two functions its tests pin._

Feature: `access-token-mount` · Tracker: #216 · Branch: `feat-216-access-token`
Spec: `docs/specs/access-token-mount.md` · Tickets: #225, #226

## Why

`docker-compose.yml` bind-mounts `${HOME}/.config/cortex/access-token` and
`${XDG_RUNTIME_DIR:-/run/user/1000}/cortex` into the app, both read-only. Docker creates a missing
bind source as an empty directory; for the token that directory is the bug (the sidecar cannot
create its file there and exits `IsADirectoryError`), and for the runtime directory it is the same
bug one step later (a root-owned directory the sidecar cannot bind its socket in). The README's
"start the sidecar before the first `up`" is a documentation workaround for a compose shape that
must not exist.

## Shape

One **one-shot** service, `access-paths`, runs `docker/access-paths.sh` as root before the app
starts, and the app declares it as a completed dependency (`depends_on: access-paths: condition:
service_completed_successfully`). The service definition is in `docker-compose.yml`: `/config` is
`${HOME}/.config/cortex` read-write, `/run/cortex` is `${XDG_RUNTIME_DIR:-/run/user/1000}/cortex`
read-write, the script itself is mounted read-only, `user: "0:0"` (a docker-created path is
root-owned) and `restart: "no"`.

The script is POSIX shell. Its contract is postconditions, not a signature:

| Input | Default | Meaning |
|---|---|---|
| `$1` | `/config` | the directory that holds the token (mounted from `${HOME}/.config/cortex`) |
| `$2` | `/run/cortex` | the socket directory (mounted from `${XDG_RUNTIME_DIR}/cortex`) |
| `UID_ARG` | `id -u` | the owner both paths are handed to |
| `GID_ARG` | `id -g` | the group both paths are handed to |

Behavior, in order:

1. `mkdir -p` both directories, then `chown $UID_ARG:$GID_ARG` them. Docker may have created either as
   root-owned; either way they are directories owned by the app user afterwards. (In compose the
   mount has already created them; the `mkdir -p` is what lets a test run the script against a
   fresh home, and it costs nothing.)
2. If a **directory** sits at `<config>/access-token`, `rmdir` it: that is the empty artifact of an
   earlier `up`. `rmdir` refuses a non-empty directory — the script must not try harder: it stops,
   prints one line naming the path (container and host form), saying the directory is not empty and
   was left alone and giving the next command, and exits 1 (compose then holds the app back instead
   of starting it into a broken mount).
3. If `<config>/access-token` is missing **or empty**, create it: 32 random bytes, hex, one line,
   `umask 077`, `chown`ed to `$UID_ARG:$GID_ARG`, `chmod 0600`. The write goes to a scratch file in
   the same directory and is renamed into place with no-clobber, under a `trap` that removes the
   scratch on every exit the script can take — an interrupted run never leaves a half-written token
   as the state. A `SIGKILL` bypasses the trap and leaves the scratch behind, which nothing reads:
   the token path is still absent or complete. A non-empty token's bytes are never rewritten (the
   sidecar may already be serving with it); the one instant it can be replaced is the empty file
   the residual below describes.
4. On **every** run, `chown` and `chmod 0600` the token that ends up there: mode and owner are
   repaired, the secret is not rotated.
5. Exit 0.

The token's format contract is the sidecar's (`_read_or_create_token`: a stripped, non-empty string;
`read_token` raises on empty). The script writes 64 hex characters — the same shape
`secrets.token_hex(32)` produces — and the round-trip test is what keeps the two generators honest.

The app keeps its two mounts **read-only and unchanged**; the token stays mode 0600; the policy file
still never reaches a long-running container. The one deliberate widening: the one-shot mounts the
directory that holds the policy, because the token file it must create lives in it. That container
runs one script we ship, has no restart policy and exits — the invariant in the spec pins that it is
the *only* service allowed to see the directory.

## Call stack

```diff
 docker compose up
+  access-paths (busybox, root, one shot)
+    sh /access-paths.sh /config /run/cortex
+      mkdir -p /config /run/cortex
+      chown $UID_ARG:$GID_ARG /config /run/cortex
+      [ -d /config/access-token ] && rmdir /config/access-token     # the #216 artifact
+      [ -s /config/access-token ] || create it, scratch + mv -n     # step 3 below
+      chown $UID_ARG:$GID_ARG /config/access-token; chmod 0600 …     # repair, never rotate
+      exit 0                                                        # compose releases the app
   cortex (as today)
     read_token(ACCESS_TOKEN_FILE)          # only when ACCESS_ENABLED=true; unchanged
```

## File tree

```diff
 docker
+  └── access-paths.sh                 # NEW — the one-shot: chown, repair, create, exit
~ docker-compose.yml                   # MODIFIED — the service + the app's depends_on + the comment
~ README.md                            # MODIFIED — the shape replaces "start the sidecar first"
 tests/unit
+  ├── test_access_paths_init.py       # NEW — runs the real script: file, 0600, repair, idempotence
~  └── test_docker_hygiene.py          # MODIFIED — the ordering edge; the policy rule narrowed to the app
 docs
+  ├── adr/0029-access-paths-init.md   # NEW — the deployment decision, with the rejected profile
~  ├── design/access-token-mount.md    # this file
~  └── specs/access-token-mount.md     # the architecture, the invariants, the tickets
```

## Type signatures

The change has no new Python signature. The two the tests pin already exist and are not modified:

```python
# src/cortex/hostaccess/__main__.py — unchanged; the script's output must satisfy it
def _read_or_create_token(path: Path) -> str: ...

# src/cortex/tools/access_client.py — unchanged; the app's reader
def read_token(path: str | Path) -> str: ...
```

The new declarations are tests. They are the contract the script must satisfy, and they are the
`new` entries of the machine part below:

```python
# tests/unit/test_access_paths_init.py
def test_the_init_leaves_a_token_file_mode_0600(tmp_path: Path) -> None: ...
def test_an_empty_directory_is_replaced_by_the_file(tmp_path: Path) -> None: ...
def test_a_directory_with_content_is_left_alone(tmp_path: Path) -> None: ...
def test_a_second_run_keeps_the_token(tmp_path: Path) -> None: ...
def test_the_sidecar_reads_the_init_token(tmp_path: Path) -> None: ...
# added by the first review round: the repair path and the interrupted run
def test_an_existing_token_is_repaired_not_rotated(tmp_path: Path) -> None: ...
def test_an_empty_token_file_is_replaced(tmp_path: Path) -> None: ...
def test_an_interrupted_run_never_leaves_a_half_written_token(tmp_path: Path) -> None: ...

# tests/unit/test_docker_hygiene.py
def test_the_access_paths_are_prepared_before_the_app_starts() -> None: ...
def test_the_policy_never_enters_the_app() -> None: ...
```

`test_the_policy_never_enters_the_container` is replaced by `test_the_policy_never_enters_the_app`,
which keeps the old assertion for every service **and** adds the narrowing: only the service that
runs `docker/access-paths.sh` may mount a path ending in `.config/cortex`, and that service must be
one-shot (`restart: "no"`, no `profiles`) and must run the shipped script.

## Premises

- **Premise**: Docker creates a directory for a missing bind source, and the sidecar then fails.
  - verdict: confirmed
  - evidence: measured in this session — a busybox with the repo's own mount expression created
    `drwxr-xr-x /run/cortex/access-token` and `_read_or_create_token` raised
    `IsADirectoryError: [Errno 21]`; the spec's `## System Architecture` carries the transcript.
- **Premise**: a container running as root can hand a docker-created directory to the host uid, and
  the `safety-store` one-shot already does exactly that.
  - verdict: confirmed
  - evidence: `docker-compose.yml` (`safety-store`: `user: "0:0"`, `mkdir -p … && chown -R
    ${UID_ARG:-1000}:${GID_ARG:-1000} /store`) and
    `tests/unit/test_docker_hygiene.py::test_the_root_owned_volumes_are_chowned_before_the_app_starts`.
- **Premise**: a compose service cannot conditionally mount, so "the mounts behind a profile" means a
  second service definition and a different `up` command.
  - verdict: confirmed
  - evidence: the `volumes:` key is per service and has no condition; `profiles:` selects whole
    services, not mounts (`docker compose config --help`, and the existing `rizzo-pii` profile).
- **Premise**: a busybox image has `od`, `tr`, `rmdir`, `chown` and `id`.
  - verdict: confirmed
  - evidence: measured — `docker run --rm busybox:1.36 sh -c 'for c in od tr rmdir chown id head; do printf "%s=" $c; command -v $c || echo MISSING; done'`
    printed `/bin/od=/bin/tr=/bin/rmdir=/bin/chown=/bin/id=/bin/head`, and
    `od -An -tx1 -N32 /dev/urandom | tr -d " \n" | wc -c` printed `64`.
- **Premise**: the token the script writes is accepted by the sidecar and by the app.
  - verdict: confirmed
  - evidence: `_read_or_create_token` strips and returns any non-empty file content
    (`src/cortex/hostaccess/__main__.py:97-118`), `read_token` rejects only empty
    (`src/cortex/tools/access_client.py:297-307`); the round-trip test is written before the script.

## Decision — a one-shot init, not a compose profile

- **Choice**: the host-access paths are prepared by a one-shot service the app waits for. It hands
  both paths to the host user and writes the token (mode 0600) through a scratch file renamed into
  place when no token is there — or the one there is empty — repairing the empty directory an
  earlier `up` left and never rotating a live secret. The app's mounts stay as they are, read-only.
  The default command stays `docker compose up`; the README's "start the sidecar before the first
  `up`" ordering step is deleted, and the operator's recovery from a checkout broken by an earlier
  version is the same command.
- **Alternatives rejected** (the full argument is ADR-0029 § Alternatives rejected):
  - **A compose profile for the host-access mounts** — a service cannot conditionally mount, so it
    needs a near-duplicate `cortex` service and `--profile access up`, and it removes the failure
    only for the operator who never enables host access.
  - **`create_host_path: false` on the two mounts, alone** — a failed `up` on every fresh machine,
    since the default `up` would then require the sidecar to have run first.
  - **Both** — the profile adds a command and a duplicated service without removing anything the
    one-shot does not already remove.
- **Consequences**: a fresh `up` writes a 0600 token into `~/.config/cortex` even when
  `ACCESS_ENABLED=false` — unavoidable, because the app's mount source must exist and the token is
  the only thing that may occupy the path. The mode and owner are repaired on every run, an empty
  file is replaced, and one residual is documented rather than coded (the spec's Architecture
  notes): a sidecar starting in the same instant can lose its token to the repair, at the price of
  one sidecar restart. The token file is created by whichever starts first (`docker compose up` or
  `cortex-host-access`) and read by the other, so the format contract is shared by two generators
  and pinned by a round-trip test rather than by convention. The `~/.config/cortex` directory
  reaches one trusted, one-shot container and still never reaches the app. And the deployment gains
  a third init service to keep honest: the hygiene test fails if the ordering edge disappears, if
  the one-shot gains a restart policy, or if another service mounts the config directory.
- **Owner sign-off**: the spec's own approval, 2026-12-09, owner in chat — "voglio che tu faccia da
  orchestratore automatico dove possibile ... le issue attualmente aperte fino ad esaurirle", with
  the spec's `## Solution` delegating exactly this choice: "a compose profile …, an init step …, or
  both — decided by the implementer against the failure it actually removes, with the README and the
  compose comment updated so the recovery is mechanical."

## External fixtures

No file stands in for a system the repo does not own: the tests run the real
`docker/access-paths.sh` with the system `sh`, and the compose assertions read the real
`docker-compose.yml`. The failure's before/after is measured against the real daemon, in the PR body.

One inline stub, declared here because it is the only stand-in in the diff: in
`test_an_interrupted_run_never_leaves_a_half_written_token`, a three-line `od` written into a
temporary `bin` directory and prepended to `PATH` prints a fragment and then blocks, so the run can
be killed inside the write window. Provenance `synthetic`: there is no captured sample of an
interrupted `od` — the stub exists to hold one moment still, not to reproduce an external output, so
it lives in the test and not in a fixtures manifest.

```json design
{
  "feature": "access-token-mount",
  "call_stack": {
    "name": "docker compose up",
    "children": [
      {
        "name": "access-paths",
        "note": "one-shot, user 0:0, restart \"no\"",
        "children": [
          {"name": "sh /access-paths.sh", "note": "chown both dirs, repair, create the token, exit", "children": []}
        ]
      },
      {
        "name": "cortex",
        "note": "unchanged mounts, depends_on service_completed_successfully",
        "children": [
          {"name": "read_token", "note": "unchanged; only when ACCESS_ENABLED"}
        ]
      }
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "docker/access-paths.sh", "note": "the one-shot: chown, rmdir the artifact, create the token 0600, exit"},
    {"kind": "add", "path": "tests/unit/test_access_paths_init.py", "note": "runs the real script: file, mode, repair, idempotence, sidecar round trip"},
    {"kind": "add", "path": "docs/adr/0029-access-paths-init.md", "note": "the deployment decision and the rejected profile"},
    {"kind": "mod", "path": "docker-compose.yml", "note": "the service, the app's depends_on, the comment"},
    {"kind": "mod", "path": "README.md", "note": "the shape replaces the start-the-sidecar-first step"},
    {"kind": "mod", "path": "tests/unit/test_docker_hygiene.py", "note": "the ordering edge; the policy rule narrowed to long-running services"},
    {"kind": "mod", "path": "docs/specs/access-token-mount.md", "note": "architecture, invariants, tickets, delivery"},
    {"kind": "mod", "path": "docs/design/access-token-mount.md", "note": "this file"}
  ],
  "signatures": [
    {
      "module": "tests/unit/test_access_paths_init.py",
      "language": "python",
      "code": "def test_the_init_leaves_a_token_file_mode_0600(tmp_path: Path) -> None: ...\n\ndef test_an_empty_directory_is_replaced_by_the_file(tmp_path: Path) -> None: ...\n\ndef test_a_directory_with_content_is_left_alone(tmp_path: Path) -> None: ...\n\ndef test_a_second_run_keeps_the_token(tmp_path: Path) -> None: ...\n\ndef test_the_sidecar_reads_the_init_token(tmp_path: Path) -> None: ...\n\ndef test_an_existing_token_is_repaired_not_rotated(tmp_path: Path) -> None: ...\n\ndef test_an_empty_token_file_is_replaced(tmp_path: Path) -> None: ...\n\ndef test_an_interrupted_run_never_leaves_a_half_written_token(tmp_path: Path) -> None: ..."
    },
    {
      "module": "tests/unit/test_docker_hygiene.py",
      "language": "python",
      "code": "def test_the_access_paths_are_prepared_before_the_app_starts() -> None: ...\n\ndef test_the_policy_never_enters_the_app() -> None: ...\n\ndef _compose() -> dict[str, Any]: ...\n\ndef _service(name: str) -> dict[str, Any]: ..."
    },
    {
      "module": "src/cortex/hostaccess/__main__.py",
      "language": "python",
      "code": "def _read_or_create_token(path: Path) -> str: ..."
    },
    {
      "module": "src/cortex/tools/access_client.py",
      "language": "python",
      "code": "def read_token(path: str | Path) -> str: ..."
    }
  ],
  "data_flow": {
    "nodes": [
      {"id": "paths.test_the_init_leaves_a_token_file_mode_0600", "module": "tests/unit/test_access_paths_init.py", "kind": "add"},
      {"id": "paths.test_an_empty_directory_is_replaced_by_the_file", "module": "tests/unit/test_access_paths_init.py", "kind": "add"},
      {"id": "paths.test_a_directory_with_content_is_left_alone", "module": "tests/unit/test_access_paths_init.py", "kind": "add"},
      {"id": "paths.test_a_second_run_keeps_the_token", "module": "tests/unit/test_access_paths_init.py", "kind": "add"},
      {"id": "paths.test_the_sidecar_reads_the_init_token", "module": "tests/unit/test_access_paths_init.py", "kind": "add"},
      {"id": "paths.test_an_interrupted_run_never_leaves_a_half_written_token", "module": "tests/unit/test_access_paths_init.py", "kind": "add"},
      {"id": "hygiene.test_the_access_paths_are_prepared_before_the_app_starts", "module": "tests/unit/test_docker_hygiene.py", "kind": "add"},
      {"id": "hygiene.test_the_policy_never_enters_the_app", "module": "tests/unit/test_docker_hygiene.py", "kind": "add"},
      {"id": "hygiene._compose", "module": "tests/unit/test_docker_hygiene.py", "kind": "keep"},
      {"id": "hygiene._service", "module": "tests/unit/test_docker_hygiene.py", "kind": "keep"},
      {"id": "main._read_or_create_token", "module": "src/cortex/hostaccess/__main__.py", "kind": "keep"},
      {"id": "access_client.read_token", "module": "src/cortex/tools/access_client.py", "kind": "keep"}
    ],
    "edges": [
      {"from": "hygiene.test_the_access_paths_are_prepared_before_the_app_starts", "to": "hygiene._compose"},
      {"from": "hygiene.test_the_access_paths_are_prepared_before_the_app_starts", "to": "hygiene._service"},
      {"from": "hygiene.test_the_policy_never_enters_the_app", "to": "hygiene._compose"},
      {"from": "hygiene.test_the_policy_never_enters_the_app", "to": "hygiene._service"},
      {"from": "paths.test_the_sidecar_reads_the_init_token", "to": "main._read_or_create_token"},
      {"from": "paths.test_the_sidecar_reads_the_init_token", "to": "access_client.read_token"}
    ]
  },
  "contracts": [
    {
      "site": "paths.test_the_init_leaves_a_token_file_mode_0600",
      "call": "subprocess.run([\"sh\", SCRIPT, config, runtime])",
      "exits": [
        {"kind": "returns", "type": "CompletedProcess(returncode=0)", "handled_at": "tests/unit/test_access_paths_init.py: assert returncode == 0, then stat() the token"},
        {"kind": "absent", "type": "the token file does not exist", "handled_at": "tests/unit/test_access_paths_init.py: is_file() and read_text() fail the test"},
        {"kind": "raises", "type": "subprocess.SubprocessError / OSError", "handled_at": "tests/unit/test_access_paths_init.py: pytest reports it as an error; the case it would hide — a script that cannot start — is also the red this test is written from"},
        {"kind": "effect", "type": "writes one file and chowns three paths under tmp_path", "handled_at": null}
      ],
      "residual": "the script's exit status and the filesystem are the contract; the one stderr assertion is that the refusal names the token path, so a clearer message keeps it green"
    },
    {
      "site": "paths.test_an_empty_directory_is_replaced_by_the_file",
      "call": "subprocess.run([\"sh\", SCRIPT, config, runtime])",
      "exits": [
        {"kind": "returns", "type": "CompletedProcess(returncode=0)", "handled_at": "tests/unit/test_access_paths_init.py: assert returncode == 0 and not config.joinpath(\"access-token\").is_dir()"},
        {"kind": "absent", "type": "the rmdir did not happen", "handled_at": "tests/unit/test_access_paths_init.py: the directory assertion fails"},
        {"kind": "raises", "type": "subprocess.SubprocessError / OSError", "handled_at": "tests/unit/test_access_paths_init.py: pytest reports it"},
        {"kind": "effect", "type": "removes one empty directory, creates the file", "handled_at": null}
      ],
      "residual": "same as the first: exit status plus the resulting filesystem are the contract; the one stderr assertion lives in the next contract, which is the test that provokes the refusal"
    },
    {
      "site": "paths.test_a_directory_with_content_is_left_alone",
      "call": "subprocess.run([\"sh\", SCRIPT, config, runtime])",
      "exits": [
        {"kind": "returns", "type": "CompletedProcess(returncode=1)", "handled_at": "tests/unit/test_access_paths_init.py: assert returncode != 0 — the run must fail, not proceed over data"},
        {"kind": "absent", "type": "the script exits 0 anyway", "handled_at": "tests/unit/test_access_paths_init.py: the non-zero assertion fails"},
        {"kind": "raises", "type": "subprocess.SubprocessError / OSError", "handled_at": "tests/unit/test_access_paths_init.py: pytest reports it"},
        {"kind": "effect", "type": "the directory and its file are still there", "handled_at": null}
      ],
      "residual": "exit status plus the resulting filesystem are the contract; the one stderr assertion is that the message contains `access-token`, so a clearer message keeps it green"
    },
    {
      "site": "paths.test_a_second_run_keeps_the_token",
      "call": "subprocess.run([\"sh\", SCRIPT, config, runtime])",
      "exits": [
        {"kind": "returns", "type": "CompletedProcess(returncode=0) twice", "handled_at": "tests/unit/test_access_paths_init.py: the two runs both succeed and the bytes are equal"},
        {"kind": "absent", "type": "the second run rotates the token", "handled_at": "tests/unit/test_access_paths_init.py: the byte comparison fails"},
        {"kind": "raises", "type": "subprocess.SubprocessError / OSError", "handled_at": "tests/unit/test_access_paths_init.py: pytest reports it"},
        {"kind": "effect", "type": "at most one write, on the first run", "handled_at": null}
      ],
      "residual": "same as the first: exit status plus the resulting filesystem are the contract"
    },
    {
      "site": "paths.test_an_interrupted_run_never_leaves_a_half_written_token",
      "call": "subprocess.Popen([\"sh\", SCRIPT, config, runtime], env={... PATH ...}) then os.killpg(..., signal.SIGKILL)",
      "exits": [
        {"kind": "returns", "type": "the killed run left no token and the next run wrote one", "handled_at": "tests/unit/test_access_paths_init.py: assert not token.exists(), then a second _run yields the 64-hex token"},
        {"kind": "absent", "type": "the run never reached the write window (no scratch file to poll for)", "handled_at": "tests/unit/test_access_paths_init.py: the poll raises AssertionError naming the missing scratch file"},
        {"kind": "raises", "type": "subprocess.SubprocessError / TimeoutExpired / OSError on killpg", "handled_at": "tests/unit/test_access_paths_init.py: a finally kills the group; pytest reports the error"},
        {"kind": "effect", "type": "one process group killed, one scratch file left behind, read by nothing", "handled_at": null}
      ],
      "residual": "the stub `od` is the only thing that keeps the window open; the assertion is on the token path, so a slower machine makes the poll wait, not the test pass"
    },
    {
      "site": "paths.test_the_sidecar_reads_the_init_token",
      "callee": "main._read_or_create_token",
      "exits": [
        {"kind": "returns", "type": "str equal to the file's stripped content", "handled_at": "tests/unit/test_access_paths_init.py: assert the returned token is the bytes the script wrote, i.e. no regeneration"},
        {"kind": "absent", "type": "a different token, i.e. the file was empty and _read_or_create_token raised", "handled_at": "tests/unit/test_access_paths_init.py: a RuntimeError fails the test"},
        {"kind": "raises", "type": "RuntimeError on an empty file, OSError on the path", "handled_at": "tests/unit/test_access_paths_init.py: an unexpected exception fails the test with its traceback"},
        {"kind": "effect", "type": "none when the file exists", "handled_at": null}
      ]
    },
    {
      "site": "paths.test_the_sidecar_reads_the_init_token",
      "callee": "access_client.read_token",
      "exits": [
        {"kind": "returns", "type": "str", "handled_at": "tests/unit/test_access_paths_init.py: assert the app's reader sees the same token"},
        {"kind": "absent", "type": "ValueError on an empty file", "handled_at": "tests/unit/test_access_paths_init.py: any exception fails the test"},
        {"kind": "raises", "type": "FileNotFoundError, ValueError, OSError", "handled_at": "tests/unit/test_access_paths_init.py: any exception fails the test"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "hygiene.test_the_access_paths_are_prepared_before_the_app_starts",
      "callee": "hygiene._service",
      "exits": [
        {"kind": "returns", "type": "dict (the app's service mapping)", "handled_at": "tests/unit/test_docker_hygiene.py: its depends_on must name access-paths as service_completed_successfully"},
        {"kind": "absent", "type": "AssertionError from _service when the key is missing", "handled_at": "tests/unit/test_docker_hygiene.py: the assert inside _service fails the test with the service name"},
        {"kind": "raises", "type": "AssertionError, KeyError on a malformed document", "handled_at": "tests/unit/test_docker_hygiene.py: pytest reports it"},
        {"kind": "effect", "type": "reads docker-compose.yml", "handled_at": null}
      ]
    },
    {
      "site": "hygiene.test_the_access_paths_are_prepared_before_the_app_starts",
      "callee": "hygiene._compose",
      "exits": [
        {"kind": "returns", "type": "dict (the whole document)", "handled_at": "tests/unit/test_docker_hygiene.py: the access-paths service is looked up, restart must be \"no\""},
        {"kind": "absent", "type": "yaml.safe_load returning None", "handled_at": "tests/unit/test_docker_hygiene.py: the isinstance assert inside _compose fails"},
        {"kind": "raises", "type": "yaml.YAMLError, AssertionError", "handled_at": "tests/unit/test_docker_hygiene.py: pytest reports it"},
        {"kind": "effect", "type": "reads docker-compose.yml", "handled_at": null}
      ]
    },
    {
      "site": "hygiene.test_the_policy_never_enters_the_app",
      "callee": "hygiene._compose",
      "exits": [
        {"kind": "returns", "type": "dict (the whole document)", "handled_at": "tests/unit/test_docker_hygiene.py: every service's mounts are inspected"},
        {"kind": "absent", "type": "None", "handled_at": "tests/unit/test_docker_hygiene.py: the isinstance assert inside _compose fails"},
        {"kind": "raises", "type": "yaml.YAMLError, AssertionError", "handled_at": "tests/unit/test_docker_hygiene.py: pytest reports it"},
        {"kind": "effect", "type": "reads docker-compose.yml", "handled_at": null}
      ]
    },
    {
      "site": "hygiene.test_the_policy_never_enters_the_app",
      "callee": "hygiene._service",
      "exits": [
        {"kind": "returns", "type": "dict (the access-paths service)", "handled_at": "tests/unit/test_docker_hygiene.py: its command, restart and profiles are the narrowing's conditions"},
        {"kind": "absent", "type": "AssertionError", "handled_at": "tests/unit/test_docker_hygiene.py: the assert inside _service fails"},
        {"kind": "raises", "type": "AssertionError, KeyError", "handled_at": "tests/unit/test_docker_hygiene.py: pytest reports it"},
        {"kind": "effect", "type": "reads docker-compose.yml", "handled_at": null}
      ]
    }
  ]
}
```
