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

## Product review

Phase 2 — product review: run.

Decision: **run** — the feature adds phone UI (a Status entry, the minions list, the minion detail
and their empty, loading, error and 404 states).

Mockup: `.scratch/product-review/mobile-minions/index.html` (self-contained HTML, no JS, no images,
no SVG; palette from `mobile/lib/design/tokens.dart` dark ramp and the app's spacing/radii).

The mockup renders the problem card, the success criteria — one or more for each persona in the user
stories (owner, developer) and one for each edge-case state (empty, loading, error, long content,
small 320 dp viewport at text scale 2.0) — and ten wireframe panels: (1) the Status screen with the
new passive Minions entry between Components and Appearance, (2) the populated list in server order
(id, type, version, state + dot, last seen), (3) the detail with identity, timeline, last known IP
and metadata, (4) the detail for a partially registered minion (null version / heartbeat / IP, no
metadata block), (5) the empty state, (6) the error state (401 / 500 / transport) with Try again,
(7) the loading state, (8) the 404 detail state, (9) the long-content / 320 dp / text-scale-2.0 edge,
and (10) the read-only boundary table (the two GETs used; token and config routes never called).

Product decisions taken here (copy and placement, within the approved plan): the Status entry is a
passive "Registered minions" card placed after Components and before Appearance; the list is one card
per minion with the mono id, "type · version" (or "version unknown"), a dot plus the state word and
last seen; detail shows the state banner, Identity, Timeline and (only when non-empty) Metadata
key/value cards; empty copy is "No minions registered" with "A minion appears here once Cortex has a
registration for it" and Try again; 404 copy is "Minion not found / This minion is no longer
registered with Cortex" with Back; error shows the server's message and Try again; the read-only
sentence on the list ("Tokens and config stay in the CLI / admin page") is part of the surface.

## Problem Statement

The owner carries the phone, and the Android app shows four surfaces — Chat, Sessions, Goals, Status — but nothing about the minions (the laptop/phone/card sensor agents) that feed Cortex. `docs/specs/mobile-app.md` § "Not done" explicitly deferred "the minions admin surface". Today the only way to see which minions are registered, with their type, version, reported state and last heartbeat, is a manual `curl` against `GET /admin/minions` with the API token or the web admin statistics section.

The pairing token is not the obstacle: both minion read routes use the same flat bearer token as `/sessions` and `/goals` (P1), and a pairing-shaped token gets HTTP 200 from them (P2 live probe). Two server-side facts shape the surface instead: the route reports `state=online` whenever any heartbeat exists, with no recency window (P3), and in the composed app registrations go to an in-memory registry while the route reads the Postgres `minions` table (P4), whose `minion_version` is never filled (P5). The surface must render the contract correctly — including an explicit empty state and nullable fields — without widening the token or pretending the data is live when the server returns `[]`.

## Solution

A read-only minions surface in the Android app, consuming `GET /admin/minions` and `GET /admin/minions/{minion_id}` exactly as shipped:

- The Status screen gets a passive "Minions" entry (no fetch on build, so `/health` stays the only call the app makes on its own); tapping it pushes the minions list.
- The list shows every registered minion with its `minion_id`, type, version (or "unknown" when null), state and last seen (`last_heartbeat_at`, relative, or "never"), with loading, empty and error states, pull-to-refresh and Try again.
- Tapping a minion pushes its detail: identity, type, version, state, `registered_at`, `last_heartbeat_at`, `last_known_ip`, and `metadata` when non-empty; same loading/error/refresh states; a 404 from the detail route renders "not found".
- No writes anywhere: no token creation/revocation, no config push, no new server route, no new dependency, no schema change. The client adds two read operations to `CortexApi` and a lenient `Minion` model.

## User Stories

1. As the owner, I open Status, tap Minions, and see every registered minion with its id, type, version and state, so that I know from the phone which sensor agents Cortex knows about.
2. As the owner, I see for each minion when it was last seen (last heartbeat, relative, or "never"), so that I can tell a silent minion from a live one.
3. As the owner, I read the server's state word (`online` / `offline`) next to a coloured dot and never by colour alone, so that the state is readable with semantics and in both themes.
4. As the owner, I tap one minion and see its detail — id, type, version, state, registered time, last heartbeat, last known IP and metadata when present — so that I can tell which device it is.
5. As the owner, when a nullable field arrives (`minion_version`, `last_heartbeat_at`, `last_known_ip`) I see "unknown" or "never" rather than a crash or a gap, so that a partially registered minion remains readable.
6. As the owner, when no minion is registered I see an honest empty state saying a minion appears once it has registered, with Try again, so that an empty table is distinguishable from an error.
7. As the owner, when the token is rejected (401), the network fails, or the server answers 500, I see the server's message and Try again, so that the failure is legible and recoverable without restarting the app.
8. As the owner, when a minion disappears between the list and the detail request (404), I see "Minion not found" and can go back, so that a removed minion does not look like a broken screen.
9. As the owner, I refresh by pulling down on the list or the detail and with the app bar refresh action, so that "last seen" can be re-read on demand; nothing polls in the background.
10. As the owner, I read long ids and metadata values at text scale 2.0 on a 320 dp screen without overflow, so that the surface stays usable.
11. As the owner, I navigate with the system back gesture / back button from the detail to the list and from the list to Status, matching the rest of the app.
12. As the owner, the surface offers no button or gesture that creates, revokes or edits anything — no minion token and no config push — so that the phone cannot write server state.
13. As the developer, the app adds no server route, no server change, no new dependency and no database migration; it calls the two existing GET routes with the existing bearer token, so that ADR-0032's "consumes, never extends" holds.
14. As the developer, the new client methods and model are covered by tests that pin the exact routes, URL encoding, null handling and the server's error envelope, so that a server-side rename fails loudly in CI.

## Premises

Measured on 2026-12-28 against `feat-256-mobile-minions` (`25c1dfa`), every command read-only from the repo root.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The pairing token can call the minion read routes: every minion route uses the same flat bearer dependency `get_api_key` as `/sessions` / `/goals`, and the token model has no scopes or roles. | `grep -n "Depends(get_api_key)" src/cortex/api/routes/minions.py; grep -n "async def get_api_key\|token_hash in _token_cache\|WHERE key_hash" src/cortex/api/auth.py; grep -nE "scope\|role\|is_admin" src/cortex/api/auth.py migrations/005_api_and_minions.sql; echo "no scope/role match: exit $?"` | `35: key: str = Depends(get_api_key),` `78:` `129:` `184:` `223:` (all five routes); `42:async def get_api_key(`; `73: if token_hash in _token_cache:`; `85: "SELECT id, key_hash, name FROM api_keys WHERE key_hash = $1 AND revoked_at IS NULL",`; `197: WHERE key_hash = $2 AND revoked_at IS NULL`; `no scope/role match: exit 1` | Confirmed |
| P2 | A pairing-shaped token (`ctx_…`, cached as startup `load_token_cache` does) gets HTTP 200 from both read routes; list and detail shapes are as `MinionResponse`; unknown id is 404 and unknown token is 401. | `uv run --frozen python - <<'PY'` (heredoc body in *Live probe* below) | `list: 200 [('laptop-minion', 'laptop', '0.2.0', 'online'), ('phone-minion', 'phone', None, 'offline')]`<br>`detail: 200 {'minion_id': 'laptop-minion', 'minion_type': 'laptop', 'minion_version': '0.2.0', 'state': 'online', 'last_known_ip': '192.168.1.5'}`<br>`missing: 404 {'detail': {'error': 'not_found', 'detail': 'Minion not found'}}`<br>`bad token: 401 {'detail': {'error': 'unauthorized', 'detail': 'Invalid API token'}}` | Confirmed |
| P3 | The route's `state` reflects recent liveness (a heartbeat within 5 minutes). | `grep -n 'state="online"' src/cortex/api/routes/minions.py; grep -n "last_heartbeat_at > NOW" src/cortex/minions/registry.py` | `59: state="online" if row["last_heartbeat_at"] else "offline",`<br>`108: state="online" if row["last_heartbeat_at"] else "offline",`<br>`113: WHERE last_heartbeat_at > NOW() - INTERVAL '5 minutes'` | Falsified — the route says `online` whenever any heartbeat exists; the 5-minute window lives only in `PostgresMinionRegistry.list_active`. The app shows `state` verbatim plus `last_heartbeat_at`, never a recency claim. |
| P4 | Minions that register over MQTT are visible through `GET /admin/minions` in the app as composed today. | `grep -rn "InMemoryMinionRegistry()\|PostgresMinionRegistry\|INSERT INTO minions" src --include='*.py'; grep -n "topics=" src/cortex/main.py` | `src/cortex/minions/registry.py:59:class PostgresMinionRegistry(MinionRegistry):`<br>`src/cortex/minions/registry.py:75: INSERT INTO minions (minion_id, minion_type, minion_version, metadata, last_heartbeat_at)`<br>`src/cortex/main.py:722: registry = InMemoryMinionRegistry()`<br>`715: topics=["minions/+/events"],  # Subscribe to all minion events` | Falsified — the composed app uses the in-memory registry and subscribes only `minions/+/events`; the route reads Postgres, and the only writer (`PostgresMinionRegistry`) is never instantiated in `src/`. On a fresh DB the list is empty; the surface renders the empty state honestly. Reported to the orchestrator; server wiring is outside this feature's paths. |
| P5 | `minion_version` is populated by registration. | `grep -n "minion_version" src/cortex/minions/models.py src/cortex/minions/registry.py src/cortex/api/schemas.py` | `src/cortex/minions/registry.py:75: ... minion_version ...`<br>`src/cortex/minions/registry.py:83: info.minion_version if hasattr(info, 'minion_version') else None,`<br>`src/cortex/api/schemas.py:167: minion_version: str \| None = None`; no match in `models.py` (`MinionInfo` has no `minion_version`) | Falsified — the shipped path always writes NULL; the app treats `minion_version` as nullable and shows "unknown". |
| P6 | The app has no minions surface or API method today; the navigation bar has four surfaces. | `grep -rni "minion" mobile/lib mobile/test \|\| echo "(no minion match)"; grep -n "enum HomeTab" mobile/lib/src/state/tabs.dart` | `(no minion match)`<br>`9:enum HomeTab { chat, sessions, goals, status }` | Confirmed |
| P7 | `docs/specs/mobile-app.md` records the minions admin surface as deferred / out of scope. | `grep -n "minions admin surface" docs/specs/mobile-app.md` | `346:- iOS, push notifications, voice, local caching of history, the minions admin surface — out of` | Confirmed |
| P8 | `CortexApi` has two implementations that both must grow the new read methods (the real client and the test fake). | `grep -rn "implements CortexApi" mobile` | `mobile/lib/src/api/cortex_api.dart:82:class HttpCortexApi implements CortexApi {`<br>`mobile/test/support/fakes.dart:36:class FakeCortexApi implements CortexApi {` | Confirmed |
| P9 | The client already unwraps the server's nested `{"detail": {"error", "detail"}}` envelope and preserves a base-path prefix, so the existing error handling covers the minion routes (404 `not_found`, 401 `unauthorized`). | `grep -n "detail\['detail'\]" mobile/lib/src/api/cortex_api.dart; grep -n "code = detail\['error'\]" mobile/lib/src/api/cortex_api.dart; grep -n "path: '\$prefix/\$path'" mobile/lib/src/api/cortex_api.dart; grep -n '"error": "not_found"' src/cortex/api/routes/minions.py; grep -n '"error": "unauthorized"' src/cortex/api/auth.py` | `299: message = detail['detail'] is String ? detail['detail'] as String : message;`<br>`300: code = detail['error'] is String ? detail['error'] as String : null;`<br>`126: path: '$prefix/$path',`<br>`97: detail={"error": "not_found", "detail": "Minion not found"},`<br>`58/66/100: unauthorized` (missing header / bad format / invalid token) | Confirmed |
| P10 | `/admin/minions` exposes two GETs plus three write endpoints (token POST/DELETE, config POST), the list is ordered `registered_at DESC`, and no existing test pins the routes. | `grep -n "@router\.\|router = APIRouter\|ORDER BY registered_at" src/cortex/api/routes/minions.py; grep -rln "admin/minions\|routes.minions" tests mobile/test \|\| echo none` | `26:router = APIRouter(prefix="/admin/minions", tags=["admin", "minions"])`<br>`29:@router.get(` `46: ORDER BY registered_at DESC` `71:@router.get(` `120:@router.post(` `177:@router.delete(` `215:@router.post(`; `none` | Confirmed |

### Live probe (P2)

Run from the repo root against this branch; the only non-verbatim line is the unrelated pyDatalog import-time `SyntaxWarning`, omitted from stdout below.

```bash
uv run --frozen python - <<'PY'
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone
from uuid import uuid4
from fastapi.testclient import TestClient
from cortex.main import create_app
from cortex.api.auth import _hash_token, _token_cache
from cortex.api.dependencies import get_db_pool

now = datetime.now(timezone.utc)
rows = [
    {"id": uuid4(), "minion_id": "laptop-minion", "minion_type": "laptop",
     "minion_version": "0.2.0", "registered_at": now, "last_heartbeat_at": now,
     "last_known_ip": "192.168.1.5", "metadata": {}},
    {"id": uuid4(), "minion_id": "phone-minion", "minion_type": "phone",
     "minion_version": None, "registered_at": now, "last_heartbeat_at": None,
     "last_known_ip": None, "metadata": {}},
]
conn = MagicMock()
conn.fetch = AsyncMock(return_value=rows)
conn.fetchrow = AsyncMock(side_effect=lambda sql, *a: next((r for r in rows if r["minion_id"] == a[0]), None))
acq = MagicMock(); acq.__aenter__ = AsyncMock(return_value=conn); acq.__aexit__ = AsyncMock(return_value=False)
pool = MagicMock(); pool.acquire = MagicMock(return_value=acq)
s = MagicMock(); s.version = "0.1.0"
with patch("cortex.main.get_settings", return_value=s):
    app = create_app()
app.dependency_overrides[get_db_pool] = lambda: pool
_token_cache[_hash_token("ctx_pairing")] = {"id": "1", "name": "phone"}
h = {"Authorization": "Bearer ctx_pairing"}
c = TestClient(app)
print("list:", c.get("/admin/minions", headers=h).status_code, [(m["minion_id"], m["minion_type"], m["minion_version"], m["state"]) for m in c.get("/admin/minions", headers=h).json()])
r2 = c.get("/admin/minions/laptop-minion", headers=h)
print("detail:", r2.status_code, {k: r2.json()[k] for k in ("minion_id", "minion_type", "minion_version", "state", "last_known_ip")})
r3 = c.get("/admin/minions/nope", headers=h)
print("missing:", r3.status_code, r3.json())
r4 = c.get("/admin/minions", headers={"Authorization": "Bearer ctx_wrong"})
print("bad token:", r4.status_code, r4.json())
PY
```

Verbatim stdout:

```text
list: 200 [('laptop-minion', 'laptop', '0.2.0', 'online'), ('phone-minion', 'phone', None, 'offline')]
detail: 200 {'minion_id': 'laptop-minion', 'minion_type': 'laptop', 'minion_version': '0.2.0', 'state': 'online', 'last_known_ip': '192.168.1.5'}
missing: 404 {'detail': {'error': 'not_found', 'detail': 'Minion not found'}}
bad token: 401 {'detail': {'error': 'unauthorized', 'detail': 'Invalid API token'}}
```

## Implementation Decisions

- **Entry point on Status, not a fifth tab.** `mobile-app.md` fixes four surfaces behind one navigation bar, and this is at most a state surface. Alternatives (L-010): (a) fifth bottom-bar destination — rejected: changes the shell contract and crowds the bar for a secondary read; (b) a tile in Goals/Sessions — rejected: wrong domain; (c) a passive Minions entry on Status pushing the list screen — chosen: Status is the presence/state surface and the shell is untouched.
- **Passive entry, no fetch on Status build.** The shell uses an `IndexedStack`, so all four screens build at startup; `mobile-app.md` says `/health` is the only call the app makes without the user starting it. The Status entry is a tappable card; the minions fetch happens only when the list screen opens.
- **Navigation.** Status → list → detail via `MaterialPageRoute` (same as goal detail); system back / predictive back pops each level.
- **Read-only boundary is structural.** `CortexApi` gains only `listMinions()` and `getMinion(id)` (both GET). No minion write operation exists on the interface, and no button on either screen issues a write; the token (`POST/DELETE /admin/minions/{id}/token`) and config (`POST /admin/minions/{id}/config`) routes are never called.
- **Lenient model.** A `Minion` value object parsed with the existing lenient helpers: `minionId`, `minionType`, `minionVersion?`, `state` (default `unknown`), `registeredAt?`, `lastHeartbeatAt?`, `lastKnownIp?`, `metadata` (map, default empty). The response's `id` UUID is not used by the app (navigation uses `minion_id`) and is not modelled; unknown fields are ignored and a missing field never crashes a screen.
- **`state` is opaque.** Displayed verbatim as the server sends it (`online`, `offline`, or anything else); the app never recomputes liveness and applies no staleness window (P3). Colour mapping: `online` → success, everything else → neutral; always a dot **plus** the word, with a semantics label (never colour alone).
- **Null fallbacks.** `minion_version` null → "unknown"; `last_heartbeat_at` null → "never"; `last_known_ip` null → "unknown"; a missing/unparseable `registered_at` → "unknown".
- **Detail path encoding.** The detail route uses a `{minion_id:path}` converter, so the client percent-encodes the id (`Uri.encodeComponent`) when building `admin/minions/<id>`; the existing base-path prefix rules apply unchanged.
- **Metadata only on detail, only when non-empty.** Rendered as `key: value` rows (scalars as text, objects/lists as compact JSON). The list row never shows metadata.
- **Manual refresh only, no polling.** Pull-to-refresh and the app-bar refresh action on both screens; no timer (unlike goal detail, a minion snapshot has no progress to follow).
- **Providers follow existing shapes.** `minionsProvider` (`AsyncNotifier` list + `refresh()`); `minionDetailProvider` (`Notifier` with `MinionDetailState { minion, loading, error }`, `open(id)` / `refresh(id)`) without the goal poll timer. The detail screen captures the controller before `dispose` (no `ref` inside `dispose`).
- **Errors.** `CortexApiException.message` is shown; the existing parser already unwraps `detail.detail` / `detail.error` (P9). A 404 on detail renders a "Minion not found" empty state; every error state offers Try again; no error is swallowed.
- **Order preserved.** The list shows rows in the server's order (`registered_at DESC`); no client sort, dedup or filtering.
- **Design system.** Only tokens and `CortexCard` / `CortexEmptyState` / `CortexSectionLabel` / `formatRelative`; no raw construction numbers outside `lib/design/` (scanned by `test/design_system_test.dart`, which covers every file under `lib/` outside `design/`). 48 dp touch targets; text wraps or ellipsizes long ids.

## Testing Decisions

- Good tests pin externally observable behaviour: the exact HTTP method and URL the client emits, the shape it parses, and what the screens show in each state; never private layout details.
- Client tests (`api_client_test.dart`):
  - `listMinions` → `GET {base}/admin/minions` with the bearer header; parses a full row and a row with `minion_version`, `last_heartbeat_at`, `last_known_ip` null and metadata missing/empty.
  - `getMinion` → `GET {base}/admin/minions/<encoded id>` (an id with a space/slash is encoded), parses detail.
  - 404 envelope → `CortexApiException(404, code: 'not_found', message: 'Minion not found')`; 401 → `unauthorized`; 500 → `internal_error`; base path prefix preserved (`https://host/cortex` → `/cortex/admin/minions`).
  - Read-only guard: with a recording transport, every minions request is a GET and no path contains `/token` or `/config`.
- Widget tests (`minions_test.dart`, against `FakeCortexApi`): Status shows the Minions entry and building Status does **not** call `listMinions`; tapping opens the list; rows show id, type, version, state and last seen; empty state; 401/transport error shows the message and Try again re-fetches; pull-to-refresh re-fetches; tapping a tile opens the detail and calls `getMinion(id)`; detail renders every field and the null fallbacks ("unknown" / "never"), shows metadata when present and omits the section when empty; 404 detail renders "Minion not found"; text scale 2.0 at 320 dp without overflow; 48 dp targets; no write affordance on either screen.
- Prior art: `sessions_goals_test.dart` (list/detail widget flow), `api_client_test.dart` (route, URL and error pins), `pairing_test.dart` (`MockClient`-based client tests), `design_system_test.dart` (token, contrast and no-magic-number scans).
- The test fake gains the two methods with defaults (empty list, null detail) so existing tests compile unchanged, plus hooks to set the list/detail and fail with a chosen `CortexApiException`.

## Out of Scope

- Any minion write path: token generation/revocation, config push, registration changes.
- Any server change, new endpoint, token scoping or migration (ADR-0032: consumes, never extends). The P4 server wiring gap is reported, not fixed here.
- Changing the server's `state` semantics or adding a client-side staleness window.
- iOS.
- Polling/background refresh, push notifications, local caching of the minion list.

## Further Notes

- Falsified premise P4: with the server composed as it is today, the list will be empty on a fresh deployment until minion registration writes the Postgres `minions` table. The screen is still correct against the shipped contract and shows the empty state; the wiring gap is reported to the orchestrator as a separate issue and is outside this feature's Review level paths.
- The server `MinionState` enum has `connecting` / `online` / `away` / `offline`, but the route only ever emits `online` / `offline` (schema default `unknown`); the UI treats `state` as an opaque string with known mappings.
- `mobile-app.md` § "Not done" lists the minions admin surface as deferred for #236; this feature supersedes that line. The implementation ticket (#270) updates that line as part of delivery (the parent spec is outside this feature's Phase 1 write scope, not outside the implementation).

## Tickets

One tracer-bullet ticket, matching the approved review level (`Tickets: 1`): the surface is one
vertical slice — API reads, model, providers, Status entry, list, detail, read-only guard and tests —
and fits one fresh context window. Published as sub-issue #270 of #256 on the GitHub tracker,
labelled `ready-for-agent`.

- #270 — Android: read-only minions list and detail (Status entry, API reads, read-only guard). Blocked by: none. Delivers the lenient `Minion` model, `listMinions()` / `getMinion(id)` on `CortexApi` and `HttpCortexApi` (plus the test fake), `minionsProvider` / `minionDetailProvider`, the passive Status "Registered minions" entry, the list screen (loading, empty, error, refresh, rows with id/type/version/state/last seen), the detail screen (identity, timeline, IP, metadata, null fallbacks, 404 "Minion not found", refresh), the read-only guard (GET-only recording-transport test, no write controls), the `docs/specs/mobile-app.md` "Not done" line update, and the client/widget/design-system tests. No server change; #257 (server `minions`-table wiring) is separate.

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Minion` | yes — the route reports `state` `online` / `offline`; registration and heartbeat move it server-side, the app only reads it | required |
| `MinionListScreen` | no — one fetch, transient loading/error/empty presentation states only | — |
| Pairing token | no — this feature only reads with it; it never writes, rotates or revokes | — |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `MinionsAPI` | route | `GET /admin/minions` | `src/cortex/api/routes/minions.py:29` |
| `MinionDetailAPI` | route | `GET /admin/minions/{minion_id}` | `src/cortex/api/routes/minions.py:71` |
| `MinionResponse` | entity | `cortex.api.schemas.MinionResponse` | `src/cortex/api/schemas.py:161` |
| `get_api_key` | symbol | `cortex.api.auth.get_api_key` | `src/cortex/api/auth.py:42` |
| `CortexApi` | module | `cortex_mobile` API seam (`listMinions`, `getMinion`) | `mobile/lib/src/api/cortex_api.dart:40` |
| `Minion` | entity | `cortex_mobile` model | `mobile/lib/src/api/models.dart` (design-time) |
| `MinionsScreen` | module | `cortex_mobile` list surface | `mobile/lib/src/ui/minions_screen.dart` (design-time) |
| `StatusScreen` | module | `cortex_mobile` entry point | `mobile/lib/src/ui/status_screen.dart` |
| `Postgres` | external | `minions` table | `migrations/005_api_and_minions.sql:17` |

### Flow

```mermaid
flowchart LR
  Owner --> Status
  Status -->|"tap Minions"| List[MinionsScreen]
  List -->|"GET /admin/minions"| API[Minions API]
  API -->|"401 / 500 / transport"| ListError["Error: server message + Try again"]
  API -->|"200 []"| ListEmpty["Empty: no minions registered"]
  API -->|"200 rows"| ListRows["Rows: id, type, version, state, last seen"]
  ListRows -->|"tap row"| Detail[MinionDetailScreen]
  Detail -->|"GET /admin/minions/{minion_id}"| API
  API -->|"404"| DetailMissing["Not found"]
  API -->|"200"| DetailData["Identity, timestamps, IP, metadata"]
  ListRows -->|"pull to refresh"| API
  DetailData -->|"pull to refresh"| API
```

### State machines

### Minion

```mermaid
stateDiagram-v2
  %% Minion — observed read-only from GET /admin/minions; the app drives no transition
  [*] --> Offline : row registered without last_heartbeat_at
  [*] --> Online : row registered with last_heartbeat_at
  Offline --> Online : heartbeat recorded (last_heartbeat_at set)
  Online --> [*] : unregistered (row deleted)
  Offline --> [*] : unregistered (row deleted)
```

The route derives `state` from the presence of `last_heartbeat_at` (P3), so `Online → Offline` does not occur while the row exists; the 5-minute `list_active` window in `PostgresMinionRegistry` is not exposed by this route. The app never triggers these transitions — it shows the state it reads plus the last heartbeat timestamp.

## Design answers

nessuna domanda aperta — every choice (entry point on Status, displayed fields, nullable fallbacks, manual refresh, read-only boundary) is inside the approved plan and decided in Implementation Decisions; the pairing-token premise is Confirmed (P1/P2) and no owner decision remains.
## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" | sha256:442d0d72e002b6cf35a5364f921488a7d84e1fade6b18a09392b43b441f3113c | sig:y5XVYkAipCcNLvblzdCwMRmUG3GBMpaqaGbH1I3SKmTfw2jpiQX75uzW7tdSP4a1Utn3+YwxgaItHTUHsR2xDw== |

## Traceability

The acceptance criteria above are pinned at the app seam by the Dart suite
(`mobile/test/api_client_test.dart`, `mobile/test/minions_test.dart`, and the design-system scan in
`mobile/test/design_system_test.dart`), which the `mobile` CI job runs with `flutter test`. The
workflow harness's `check_traceability.py` guard resolves Python test nodeids only, so the
resolvable check named in each row is the Python contract test in
`tests/unit/test_mobile_minions_contract.py`: it reads the real Dart and repository files and
asserts that every Dart test named in the Mobile test column exists, that the source carries the
pinned contracts (the passive Status card, the detail and list states, the read-only boundary and
no new dependency, route or migration), and that CI runs analyze, test and the release build.
AC-5, AC-6 and AC-7 are verified in Python directly: the workflow is read from
`.github/workflows/ci.yml`, the "Not done" section from `docs/specs/mobile-app.md`, and the demo
script and demo test from `tests/app/demo/mobile-minions.py` and
`mobile/test/minions_demo_test.dart`.

| RF | Tests | Mobile test (Dart, run by the `mobile` CI job) | NFR |
|---|---|---|---|
| AC-1 | `tests/unit/test_mobile_minions_contract.py::test_ac1_status_entry_and_list_rows_are_pinned_by_the_dart_suite` | `mobile/test/minions_test.dart` — "Status shows Registered minions between Components and Appearance without fetching"; `mobile/test/minions_test.dart` — "tapping the Status card opens the list and fetches once"; `mobile/test/minions_test.dart` — "the list shows rows in server order with id, type, version, state dot and last seen" | — |
| AC-2 | `tests/unit/test_mobile_minions_contract.py::test_ac2_detail_rendering_nulls_404_errors_and_refresh_are_pinned` | `mobile/test/minions_test.dart` — "tapping a tile opens the detail and calls getMinion with the id"; `mobile/test/minions_test.dart` — "renders state banner, identity, timeline, IP and metadata"; `mobile/test/minions_test.dart` — "null fields fall back to unknown and never, and empty metadata is omitted"; `mobile/test/minions_test.dart` — "a 404 shows Minion not found and Back returns to the list"; `mobile/test/minions_test.dart` — "refresh action and pull-to-refresh reload the detail"; `mobile/test/api_client_test.dart` — "getMinion GETs /admin/minions/<encoded id> and parses the detail"; `mobile/test/api_client_test.dart` — "minion error envelopes become CortexApiException with the server detail" | — |
| AC-3 | `tests/unit/test_mobile_minions_contract.py::test_ac3_list_states_refresh_and_edge_layout_are_pinned` | `mobile/test/minions_test.dart` — "the list shows a spinner while loading and never the empty state"; `mobile/test/minions_test.dart` — "the empty list is honest and Try again re-fetches"; `mobile/test/minions_test.dart` — "app bar refresh and pull-to-refresh both re-fetch"; `mobile/test/minions_test.dart` — "minionsProvider lists minions in server order and refresh re-fetches"; `mobile/test/minions_test.dart` — "long list content fits a 320 dp screen at text scale 2.0"; `mobile/test/minions_test.dart` — "long detail content and metadata fit a 320 dp screen at text scale 2.0" | — |
| AC-4 | `tests/unit/test_mobile_minions_contract.py::test_ac4_read_only_boundary_is_structural` | `mobile/test/api_client_test.dart` — "read-only guard: every minions request is a GET under /admin/minions with no token or config path"; `mobile/test/api_client_test.dart` — "CortexApi declares only the two read minion methods and no write minion path"; `mobile/test/minions_test.dart` — "neither screen renders a write affordance" | — |
| AC-5 | `tests/unit/test_mobile_minions_contract.py::test_ac5_ci_runs_analyze_test_and_release_build_and_named_tests_exist` | `mobile/test/api_client_test.dart` — "Minion.fromJson parses a full row and null/missing fields leniently"; `mobile/test/api_client_test.dart` — "listMinions GETs /admin/minions with bearer and base path in server order"; `mobile/test/design_system_test.dart` — "no widget file carries a raw construction number"; `mobile/test/design_system_test.dart` — "the scanner is able to fail" | — |
| AC-6 | `tests/unit/test_mobile_minions_contract.py::test_ac6_mobile_app_not_done_no_longer_lists_the_minions_surface` | - | — |
| AC-7 | `tests/unit/test_mobile_minions_contract.py::test_ac7_demo_covers_all_acceptance_criteria_and_drives_only_the_two_gets` | `mobile/test/minions_demo_test.dart` — "AC-1 — Status shows the passive Registered minions card, then the list loads rows in order"; `mobile/test/minions_demo_test.dart` — "AC-2 — the detail renders fields, nulls and metadata, with 404, errors and refresh"; `mobile/test/minions_demo_test.dart` — "AC-3 — the list shows loading, empty, error and refresh, and 320 dp text scale 2 fits"; `mobile/test/minions_demo_test.dart` — "AC-4 — every minions request is a GET under /admin/minions and no write control exists"; `mobile/test/minions_demo_test.dart` — "AC-7 — the paired app flows Status to Minions to detail to refresh through two GET routes" | — |

No `N-n` row is referenced: phase 3 is skipped by the approved plan, so the spec carries no
`### System invariants` table; the design's contracts and their exits are the phase-5 artefact
(`docs/design/mobile-minions.md`).

**Demo** (`lib` surface): `tests/app/demo/mobile-minions.py` walks AC-1..AC-7 in order against the
checkout — AC-1/2/3/4/7 through `mobile/test/minions_demo_test.dart` on the real `HttpCortexApi`
recording transport, AC-5 through `flutter analyze` and the named client/widget/design-system
suites, and AC-6 by reading `docs/specs/mobile-app.md` — writing its transcript outside git at
`~/.local/state/agentic-workflow/demos/mobile-minions/run.txt`. No device or live Cortex server
is attached, so the live Android rendering and a running server stay unverified as recorded in
`mobile-app.md`.

## Delivery

- #270 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/278 · Model: docs/models/mobile-minions.md · Mutation: n/a — waived at review level med
