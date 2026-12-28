---
feature: mobile-device-verification
repo: salvatorebottiglieri/botti-agent
branch: feat-254-mobile-device-verification
tracker: #254
---

# Mobile device verification — checklist and scripts for a physical device

> Tracker: issue #254. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | verification checklist, premise falsification and model | — | — |
| 2 · Product review | skip | no UI: checklist and verification scripts only | — | — |
| 3 · System architecture | skip | verification preparation only: no architecture change | — | — |
| 4 · Tickets | run | checklist, device run, live-instance script | — | — |
| 5 · Program design | skip | no production code or program-design signatures; checklist and scripts only | — | — |
| 6 · Implement-loop | run | — | — | cli |

Approved: 2026-12-28, owner in chat — "Sessione prepara, tu provi (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-device-verification.md`, `docs/verification/`, `tests/app/demo/mobile-device-verification.sh` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | low — read paths: docs/specs/mobile-device-verification.md, docs/verification/, tests/app/demo/mobile-device-verification.sh; stored data: no; public surface: no; tickets: 1 |
| Decision | low |
| Axis | spec |
| Approved | 2026-12-28, owner in chat — "Sessione prepara, tu provi (Recommended)" |
