---
feature: mobile-offline-resume
repo: salvatorebottiglieri/botti-agent
branch: feat-251-mobile-offline-resume
tracker: #251
---

# Mobile offline cache and stream resume

> Tracker: issue #251. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | offline/loading/error states in the app | — | — |
| 3 · System architecture | run | event-store resume contract on the server and the client cache boundary | — | — |
| 4 · Tickets | run | server resume contract, client cache, reconnect wiring | — | — |
| 5 · Program design | run | resume stream types and cache signatures | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-offline-resume.md`, `mobile/lib/`, `mobile/test/`, `src/cortex/` |
| Stored data | yes |
| Public surface | yes |
| Tickets | 1 |
| Suggested | high — read paths: docs/specs/mobile-offline-resume.md, mobile/lib/, mobile/test/, src/cortex/; stored data: yes; public surface: yes; tickets: 1; not med because stored data: yes |
| Decision | high |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |
