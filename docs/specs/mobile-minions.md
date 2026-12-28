---
feature: mobile-minions
repo: salvatorebottiglieri/botti-agent
branch: feat-256-mobile-minions
tracker: #256
---

# Mobile minions surface (read-only)

> Tracker: issue #256. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | new minions screen in the app | — | — |
| 3 · System architecture | skip | read-only consumption of the existing /admin/minions routes; no new server contract | — | — |
| 4 · Tickets | run | minion list, detail, read-only guard | — | — |
| 5 · Program design | run | data mapping and screen state | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-minions.md`, `mobile/lib/`, `mobile/test/` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | med — read paths: docs/specs/mobile-minions.md, mobile/lib/, mobile/test/; stored data: no; public surface: no; tickets: 1; not low because mobile/lib/ is code, not a document or a test |
| Decision | med |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |
