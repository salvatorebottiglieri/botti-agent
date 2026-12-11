# ADR-0031: The guards are a verbatim copy, pinned and attributed

## Status

Accepted (2026-12-11) — the implementation day. The choice was delegated, not
made by the implementer. The owner's issue #229 (2026-12-10) carries the two
command lines, both written against a repository-local `guards/` path:

> "generate `docs/models/README.md` (`python3 guards/system_map.py --write`) and commit it"
>
> "add both checks to `.github/workflows/ci.yml` (a `guards` job: `system_map.py --check`, `check_design.py --gate`, `check_model.py --gate`, and `docker compose config -q`)"

and the owner's orchestration brief to the implementation agent (2026-12-10)
names the decision and the alternatives to weigh, verbatim:

> "Weigh vendoring a copy under `guards/`, a `git clone` step of the workflow repo, or a small local wrapper that pins the guards' version; record the choice as a load-bearing `## Decision` with consequences."

Spec: [`docs/specs/guards-ci.md`](../specs/guards-ci.md). Design:
[`docs/design/guards-ci.md`](../design/guards-ci.md).

## Context

The mechanical guards (`system_map.py`, `check_model.py`, `check_design.py`,
`model_facts_python.py`) live in the **private** `agentic-workflow` repository,
outside this one. Until now CI ran none of them: the model index was never
committed, and `docker compose config -q` existed only in the workflow's gate
list. A guard a session runs by hand is a prompt, not a check — it is green
because nobody ran it, and stale or missing on the next session.

The access path is the decision: CI must reach the guards without a laptop and
without a token, and it must run the *same* guard set a session runs.

## Decision

`guards/` holds a **verbatim copy** of the four scripts, pinned at workflow
commit `2a3bb3bb0a543bb9d5a2749113e8c14d5b4b83c9` (the release that fixed import
resolution, #228). `guards/PROVENANCE.md` records the source path, that commit
and the refresh command: it is the refresh contract. CI runs the scripts from
the checkout, so the job needs no dependency install, no secret and no network.

The copy is verbatim because a copy that is edited is a fork nobody refreshes:
the code the session runs and the code CI runs must be the same bytes. The
refresh command, the pin's table and the offline-equality caveat live in
`guards/PROVENANCE.md`, their one home.

## Alternatives considered

- **A `git clone` step of `agentic-workflow` with a PAT.** Rejected: the
  repository is private, so the step needs a new credential in `secrets`, breaks
  on fork pull requests, and its failure mode is "cannot run" rather than "runs
  and is red".
- **A wrapper pinning the public `agentic-dev-kit` export.** Rejected on
  measurement: `master`/`v0.6.0` has no `system_map.py`, and the other three
  files differ, so the gate would check a different guard set than a session —
  the silent divergence this issue exists to close. It also adds a network
  fetch.
- **A `git submodule` of the private repository.** Rejected: the same credential
  problem as the clone, plus a checkout that must be initialised in every
  clone.

## Consequences

- The gate is self-contained: no secret, no network, and it runs on a fork's
  pull request exactly as on a branch.
- Two copies of the scripts exist. `PROVENANCE.md` is the refresh obligation; a
  guard that changes upstream and not here leaves this repository's gate
  weaker than the session's. That is the honest cost of the choice, to be
  weighed again if the public export ever carries the guards.
- The vendored guards are modules of the tree, so the generated index lists the
  four of them and its `unmapped-modules` finding grows by four. The workflow's
  own map carries the same artefact (120 unmapped there), so this is accepted
  noise, not a gate.
- `ruff`, `mypy` and `import-linter` do not read `guards/`: they run over
  `src`/`tests` only, and the copied files are not reformatted.
