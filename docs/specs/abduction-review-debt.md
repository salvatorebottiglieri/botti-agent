---
feature: abduction-review-debt
repo: salvatorebottiglieri/botti-agent
branch: feat-224-abduction-debt
tracker: #224
---

# Abduction review debt: one shared fake, one concern per module

> Tracker: issue #224, items 1 and 2 (both advisory, neither fatal).

## Problem Statement

Two test fakes in `tests/validation/abduction/test_service.py` are `tests/memory/test_fact_store_evidence.py`'s pair with reworded docstrings (~88 duplicated lines), so a store-contract change has to be made twice. And `src/cortex/validation/abduction.py` is 432 lines carrying four concerns — the prompt, the response parser, the gate and the service — so a change to one of them reads through all four.

## Solution

A shared fake reachable from both packages through a `conftest.py` fixture (a cross-package import does not resolve because `tests/memory` has no `__init__.py`). The abduction module splits on its existing seams into prompt+parser | gate | service, keeping `cortex.validation`'s published door unchanged.

## User Stories

1. As the maintainer, the fake store contract lives in one place both test packages see.
2. As a reviewer, the prompt, the parser, the gate and the service can be read and changed one at a time.

## Premises

Measured on 2026-12-10 against `origin/develop@8170e28` by the coordinator.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The two fakes are duplicated, not shared | `grep -n "^class Fake" tests/validation/abduction/test_service.py tests/memory/test_fact_store_evidence.py` | `FakeFactRepository` at `test_service.py:40` and `test_fact_store_evidence.py:41`; `FakeAsyncEvidenceStore` at `:86` and `:82` | Confirmed |
| P2 | A cross-package import would not resolve, so a fixture is the fix | `ls tests/memory/__init__.py` | absent (the abduction package has one) | Confirmed |
| P3 | The four concerns are separable on existing definitions | `grep -n "^class \|^def " src/cortex/validation/abduction.py` | `abduction_prompt` `:99`, parser `_parse_hypothesis` `:130` / `parse_hypotheses` `:152`, `AbductionGate` `:183`, `AbductionService` `:270` | Confirmed |
| P4 | The published door is `cortex.validation`, so an internal split does not change a module boundary | `grep -n "abduction" src/cortex/validation/__init__.py` | `__init__.py:3-10` re-exports `abduction_prompt` and the classes; `main.py` imports the door | Confirmed |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the issue carries the findings; the spec transcribes them and falsifies its premises |
| 2 · Product review | skip | no UI |
| 3 · System architecture | skip | the split stays inside `cortex.validation` and its published door does not move; no new component, layer edge or contract |
| 4 · Tickets | skip | two edits under one issue |
| 5 · Program design | skip | a mechanical move of existing functions into sibling modules plus a test fixture: no new signature, no new control flow |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

Model skipped — no flow, no interaction, no state.

## Tickets

- #224 — a shared fake fixture both test packages see, and the abduction module split on its four concerns. Blocked by: none.

## Delivery

- #224 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/231 · Model: n/a — no flow, no interaction, no state · Mutation: abduction-review-debt-mutation
