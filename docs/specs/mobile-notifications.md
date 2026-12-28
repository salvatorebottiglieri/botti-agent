---
feature: mobile-notifications
repo: salvatorebottiglieri/botti-agent
branch: feat-249-mobile-notifications
tracker: #249
---

# Mobile notifications — local for foreground events, push over ntfy for background events

> Tracker: issue #249. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | notification UX (permission ask, notification content, consent deep link) | — | — |
| 3 · System architecture | run | ntfy publisher, server event hook and Android subscription contract | — | — |
| 4 · Tickets | run | server publisher, Android local notifications, push subscription | — | — |
| 5 · Program design | run | notification seam, payload contract and client wiring | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-notifications.md`, `mobile/lib/`, `mobile/test/`, `src/cortex/`, `docker-compose.yml` |
| Stored data | yes |
| Public surface | yes |
| Tickets | 1 |
| Suggested | high — read paths: docker-compose.yml, docs/specs/mobile-notifications.md, mobile/lib/, mobile/test/, src/cortex/; stored data: yes; public surface: yes; tickets: 1; not med because stored data: yes |
| Decision | high |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |
