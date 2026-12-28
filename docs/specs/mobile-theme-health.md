---
feature: mobile-theme-health
repo: salvatorebottiglieri/botti-agent
branch: feat-255-mobile-theme-health
tracker: #255
---

# Mobile theme persistence and per-component health history

> Tracker: issue #255. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | status screen history UI and persisted theme choice | — | — |
| 3 · System architecture | skip | small client-only persistence and UI change; no new contract | — | — |
| 4 · Tickets | run | theme persistence, health history, tests | — | — |
| 5 · Program design | run | persistence seam and status view state | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-theme-health.md`, `mobile/lib/`, `mobile/test/` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | med — read paths: docs/specs/mobile-theme-health.md, mobile/lib/, mobile/test/; stored data: no; public surface: no; tickets: 1; not low because mobile/lib/ is code, not a document or a test |
| Decision | med |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |
