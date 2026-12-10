---
feature: docker-hygiene
repo: salvatorebottiglieri/botti-agent
branch: feat-214-docker-hygiene
tracker: #214
---

# Docker build context hygiene

> Tracker: issue #214.

## Problem Statement

The repo has no `.dockerignore`, so `docker build` ships the whole working tree as build context: `.git/` (12 MB), `.venv/` (130 MB), `__pycache__`, test caches and local databases. It slows every build, can leak local state into layers, and a stale `__pycache__` was already observed being copied into the non-root image built for #120.

## Solution

A `.dockerignore` that keeps the context to what the `Dockerfile` copies plus what the build needs, and a mechanical check that the context does not contain `.git` or `.venv` so the rule cannot rot.

## User Stories

1. As the developer, `docker build` ships only what the image needs.
2. As the maintainer, a test or CI step fails if the ignore file stops covering `.git`/`.venv`.

## Premises

Measured on 2026-12-09 against `origin/develop@46df3ed` by the coordinator.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | There is no `.dockerignore` | `ls -a` | no `.dockerignore` entry | Confirmed |
| P2 | The `Dockerfile` copies exactly four sources | `grep -n COPY Dockerfile` | `:20` `pyproject.toml uv.lock`, `:29` `src/`, `:30` `migrations/` | Confirmed |
| P3 | The context is large today | `du -sh .git .venv` | 12M `.git`, 130M `.venv` | Confirmed |
| P4 | CI builds the image on every PR | `grep -n "docker build" .github/workflows/ci.yml` | the `build` job runs `docker build -t cortex:ci .` | Confirmed |

## Phase plan

| Phase | Decision | Reason |
|---|---|---|
| 1 · Design & alignment | run | the issue is the design; the spec transcribes it and falsifies its premises |
| 2 · Product review | skip | no UI |
| 3 · System architecture | skip | no new component, boundary or contract: one ignore file plus a check |
| 4 · Tickets | skip | the issue is the single ticket; no split is worth the ceremony |
| 5 · Program design | skip | pure config/data: no new signature, no control flow to design |
| 6 · Implement-loop | run | — |

Approved: 2026-12-09, owner in chat — "voglio che tu faccia da orchestratore automatico dove possibile ... le issue attualmente aperte fino a esaurirle" and "ogni agente deve usare il workflow ovviamente".

Model skipped — no flow, no interaction, no state: a build-context filter and a check.

## Tickets

- #214 — a `.dockerignore` plus a check that the context excludes `.git` and `.venv`. Blocked by: none.

## Delivery

Measured with `DOCKER_BUILDKIT=0 docker build --target nonexistent .` (the daemon's "Sending build
context" line): **131.8 MB** at `46df3ed`, **1.39 MB** on this branch — the allowlist is the Dockerfile's
four `COPY` sources, and `**/__pycache__` keeps the bytecode out of a re-included `src/`.
The check (`tests/unit/test_docker_hygiene.py`, three build-context tests) is pinned by the
`docker-hygiene-mutation-r3` matrix (control red with `1 failed`, 6/6 `pinned`, each a real assertion
failure under the project venv): re-including `.git` or `.venv`, dropping the deny-by-default `*`,
narrowing `**/__pycache__` to the root, dropping a copied source, or matching the full path without its
ancestors each go red.

- #214 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/227 · Model: n/a — pure build config: no entity, flow, interaction or state · Mutation: docker-hygiene-mutation-r3
