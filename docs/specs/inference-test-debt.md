---
feature: inference-test-debt
repo: salvatorebottiglieri/botti-agent
branch: feat-213-inference-debt
tracker: #213
---

# Inference test debt: one shared fake, one honest error

> Tracker: issue #213, items 1 and 4. Items 2 and 3 are documented declines in the issue and stay declined unless a reviewer shows redundancy. Item 5 (superseded report rows) is not code and is tracked by the audit-repair session, not here.

## Problem Statement

Two of the three test modules under `tests/memory/inference/` each rebuilt the same fake repository and CPT store — 44 non-blank lines across the two class bodies (25 in `test_service.py`, 19 in `test_labelled_periods.py`) — so a change to the store contract has to be made twice; the third, `test_store.py`, builds the real `PostgresCPTStore` over a `MagicMock` session instead of a fake. The two copies had already drifted: one carried `load_calls`/`observed`, the other carried neither. And `FactStore.store_inferred` (and its sibling `add_fact`) raise a bare `Exception("Fact update not return the new fact")`, which no caller can distinguish from a bug.

## Solution

One shared fake per concern in `tests/memory/inference/conftest.py`, imported by the two modules that build it (`from .conftest import FakeCPTStore, FakeFactRepository`; `tests/memory/inference/__init__.py` makes it the same module pytest loads as `inference.conftest`). A plain `pytest.fixture` is not the mechanism: the fakes are constructed inside the modules' `_service`/`_wired`/`_infer` helpers with arguments a fixture cannot supply, so fixtures would have rewritten every one of the 18 call sites those helpers serve. `test_store.py`'s `mock_session`/`store` fixtures are not duplicated anywhere and stay local. The two bare `raise Exception` sites become `RuntimeError`, fixed in one pass so both paths stay symmetric.

## User Stories

1. As the maintainer, the store contract lives in one fake, not two.
2. As a caller, a failed fact update raises a type I can catch and distinguish.

## Premises

Measured on 2026-12-10 against `origin/develop@8170e28` by the coordinator.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | Two of the three inference test modules each define their own fake repository and CPT store; the third builds the real store over a mocked session | `grep -ln "class Fake" tests/memory/inference/*.py` | `test_labelled_periods.py` and `test_service.py` define fakes; `test_store.py` builds its store inline | Confirmed |
| P2 | The package can host a shared `conftest.py` | `ls tests/memory/inference/__init__.py` | present | Confirmed |
| P3 | The bare `Exception` sites are exactly two, in the same file, same message | `grep -n "raise Exception" src/cortex/memory/fact_store.py` | `:118` and `:200`, both `Exception("Fact update not return the new fact")` | Confirmed |
| P4 | No production caller catches `Exception` narrowly around these calls (so the type change is safe) | `grep -rn "Fact update not return" src tests` | only the two raise sites; no `except Exception` handler keys on the message | Confirmed |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the issue carries the findings; the spec transcribes them and falsifies its premises |
| 2 · Product review | skip | no UI |
| 3 · System architecture | skip | no new component, boundary or contract; test scaffolding and an exception type |
| 4 · Tickets | skip | two small edits under one issue; a split is ceremony |
| 5 · Program design | skip | no new signature: a shared fake and a raise-site change |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

Model skipped — no flow, no interaction, no state.

## Tickets

- #213 — one shared fake in `tests/memory/inference/conftest.py` and `RuntimeError` at both fact-store raise sites. Blocked by: none.

## Delivery

- #213 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/230 · Model: n/a — no flow, no interaction, no state (the `Model skipped` line above) · Mutation: inference-test-debt-mutation-r3

## As built

Where the shipped change differs from the text above, and the measurement that moved it.

- **The sharing mechanism is an import, not a `pytest.fixture`.** The approved Solution named a fixture; the fakes are
  built inside the modules' `_service`/`_wired`/`_infer` helpers with arguments a fixture cannot supply, and 18 call
  sites reach them that way. A fixture would have rewritten all of them for no behavioural gain, so the modules import
  the classes from `conftest.py` (the form `tests/unit/hostaccess/` already uses). The stated intent — one fake for the
  store contract, not one per module — is met; the Spec axis reviewed the deviation as `pass` / `advisory`.
- **Two modules duplicated the fakes, not three, and it was 44 lines, not 33.** `test_store.py` builds the real
  `PostgresCPTStore` over a `MagicMock` session. The count is the non-blank class bodies at `8170e28` (25 + 19); the
  two copies had already drifted.
- **The shared fake needed its own witness.** The mutation prover's first matrix (`inference-test-debt-mutation`) had
  the control red and the `RuntimeError` mutant pinned, but both mutants of the shared fake stayed green: no test
  discriminated the fake's accumulation or its type filter. `tests/memory/inference/test_fakes.py` pins the two
  promises; `inference-test-debt-mutation-r3` re-runs all four and every mutant is pinned. (`-r2` is a mis-targeted
  run of the same mutants against the `test_service.py` tests, kept in the store because the store is append-only.)
