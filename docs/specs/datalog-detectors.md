---
feature: datalog-detectors
repo: salvatorebottiglieri/botti-agent
branch: feat-122-datalog-detectors
tracker: #122
---

# Datalog rules as symbolic pattern detectors

> Tracker: issue #122. Owner: the published issue carries the design; this file is its transcription into the workflow's spec, so the harness can judge the phases.

## Problem Statement

The Learning module says "pattern score = 0.87" and nothing can explain why. A detector that cites the facts that support it turns a score into an explainable pattern, which is what the memory context and the Recommender need.

## Solution

A rule catalogue evaluated by the existing PyDatalog engine over the fact store: rules are data, detectors read facts, emit `pattern.detected` with the supporting fact ids. Distinct from ADR-0007/#27–29 (concept validation) and from the learned-rule system (`src/cortex/rules`, ADR-0020).

## User Stories

1. As the user, I can see why Cortex thinks a pattern exists, with the facts that support it.
2. As the maintainer, adding a detector is adding a `.dl`-style rule, not a code path.

## Premises

Measured on 2026-12-09 against `origin/develop@af2bb49` by the coordinator, reading the named files.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The PyDatalog engine exists, is process-global, and is serialised by a lock | `grep -n "class .*Engine\|_ENGINE_LOCK" src/cortex/validation/logic_engine.py` | `logic_engine.py:229` `class LogicEngine`; `:36` `_ENGINE_LOCK = threading.RLock()` | Confirmed |
| P2 | Facts are read through one seam | `grep -n "def list_facts" src/cortex/memory/fact_store.py` | `fact_store.py:188`: `async def list_facts(self, session_id, fact_type=None) -> list[Fact]` | Confirmed |
| P3 | The event bus publishes domain events with `publish` | `grep -n "async def publish" src/cortex/events/bus.py` | `bus.py:156`: `async def publish(self, event: BaseEvent) -> None` | Confirmed |
| P4 | `src/cortex/rules` is the learned-rule system (LLM-derived rules), not a detector catalogue | `head -25 docs/specs/rule-system.md` | the spec states rules are the fourth dimension of the context bundle, built from feedback (`src/cortex/rules/`) | Confirmed |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the published issue #122 is the design; the spec transcribes it and falsifies its premises above |
| 2 · Product review | skip | no UI |
| 3 · System architecture | run | new module placement against the boundary contracts (ADR-0022/0023) and a new event payload |
| 4 · Tickets | run | the issue is the single ticket |
| 5 · Program design | run | new signatures, a rule format and a detector loop |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

Model skipped — no flow, no interaction, no new lifecycle entity: a detector emits events over existing facts.

## Tickets

- #122 — Datalog rules as symbolic pattern detectors (single ticket; this issue). Blocked by: none.

## Delivery

- #122 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/201 · Model: n/a — no new state machine or lifecycle entity · Mutation: none — no migration, no new table; the rules are files under `src/cortex/learning/patterns/rules/`
