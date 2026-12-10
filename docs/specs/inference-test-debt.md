---
feature: inference-test-debt
repo: salvatorebottiglieri/botti-agent
branch: feat-213-inference-debt
tracker: #213
---

# Inference test debt: one shared fake, one honest error

> Tracker: issue #213, items 1 and 4. Items 2 and 3 are documented declines in the issue and stay declined unless a reviewer shows redundancy. Item 5 (superseded report rows) is not code and is tracked by the audit-repair session, not here.

## Problem Statement

Three test files under `tests/memory/inference/` each rebuild the same fake repository and CPT store (~33 duplicated lines), so a change to the store contract has to be made three times. And `FactStore.store_inferred` (and its sibling `add_fact`) raise a bare `Exception("Fact update not return the new fact")`, which no caller can distinguish from a bug.

## Solution

One shared fake per concern, visible to the three test modules through a `conftest.py` fixture (the package has an `__init__.py`, so a fixture is the smallest thing that works). The two bare `raise Exception` sites become `RuntimeError`, fixed in one pass so both paths stay symmetric.

## User Stories

1. As the maintainer, the store contract lives in one fake, not three.
2. As a caller, a failed fact update raises a type I can catch and distinguish.

## Premises

Measured on 2026-12-10 against `origin/develop@8170e28` by the coordinator.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The three inference test files each build their own fakes | `grep -ln "class Fake" tests/memory/inference/*.py` | `test_labelled_periods.py` and `test_service.py` define fakes; `test_store.py` builds its store inline | Confirmed |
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
| 5 · Program design | skip | no new signature: a fixture and a raise-site change |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

Model skipped — no flow, no interaction, no state.

## Tickets

- #213 — one shared fake in `tests/memory/inference/conftest.py` and `RuntimeError` at both fact-store raise sites. Blocked by: none.

## Delivery

To be filled by phase 6.
