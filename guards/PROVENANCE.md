# Provenance

The four scripts here are a **byte for byte** copy of the `agentic-workflow`
guards, never reformatted or edited: a reformatted copy is not a copy, and an
edited one is a fork nobody refreshes. The code a session runs and the code CI
runs must be the same bytes.

| File | Source | Commit | Copied |
|---|---|---|---|
| `guards/system_map.py` | `agentic-workflow/guards/system_map.py` | `2a3bb3bb0a543bb9d5a2749113e8c14d5b4b83c9` | 2026-12-11 |
| `guards/check_model.py` | `agentic-workflow/guards/check_model.py` | `2a3bb3bb0a543bb9d5a2749113e8c14d5b4b83c9` | 2026-12-11 |
| `guards/check_design.py` | `agentic-workflow/guards/check_design.py` | `2a3bb3bb0a543bb9d5a2749113e8c14d5b4b83c9` | 2026-12-11 |
| `guards/model_facts_python.py` | `agentic-workflow/guards/model_facts_python.py` | `2a3bb3bb0a543bb9d5a2749113e8c14d5b4b83c9` | 2026-12-11 |

Why a copy, not a clone or submodule: `agentic-workflow` is private, so a clone
step needs a PAT in `secrets` and breaks on fork pull requests; a submodule has
the same credential problem plus an uninitialised checkout. The public
`agentic-dev-kit` export has no `system_map.py`, so it cannot stand in. The copy
is the only shape whose failure mode is a stale copy — visible, mechanical,
fixed in one command — rather than a job that cannot run at all.

How to refresh:

```sh
cp ~/agentic-workflow/guards/{system_map.py,check_model.py,check_design.py,model_facts_python.py} guards/
```

Then bump the `Commit` column above, regenerate the index with
`python3 guards/system_map.py --write`, and run
`uv run pytest tests/unit/test_guards_ci.py -q`. Commit all four scripts, this
manifest, and the regenerated `docs/models/README.md` together.

What this cannot check: offline equality with the source commit. The manifest
states which bytes the copy came from, but no test can reach the private
repository to prove it; `test_every_vendored_guard_has_a_provenance_row` checks
that every script has a row with a 40-hex commit, and refreshing honestly remains
the maintainer's obligation.
