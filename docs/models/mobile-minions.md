---
feature: mobile-minions
area: mobile
entities: [Minion, MinionListScreen]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/256
---

# Model: mobile-minions

A read-only minions surface in the Android app: a passive entry on Status, the
registered minions list and one minion's detail, consuming the shipped
`GET /admin/minions` and `GET /admin/minions/{minion_id}` routes. The feature is
#256 (ticket #270); this model is the as-built snapshot of the design model in
[`docs/specs/mobile-minions.md`](../specs/mobile-minions.md) § `## Model`. Spec:
[`docs/specs/mobile-minions.md`](../specs/mobile-minions.md); design:
[`docs/design/mobile-minions.md`](../design/mobile-minions.md); decision:
[ADR-0032](../adr/0032-flutter-mobile-client.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Minion` | yes — the route reports `state` `online` / `offline`; registration and heartbeat move it server-side, the app only reads it | required, see [Minion](#minion) |
| `MinionListScreen` | no — one fetch, transient loading/error/empty presentation states only | — |
| Pairing token | no — this feature only reads with it; it never writes, rotates or revokes | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `MinionsAPI` | route | `src.cortex.api.routes.minions.list_minions` | `src/cortex/api/routes/minions.py:34` |
| `MinionDetailAPI` | route | `src.cortex.api.routes.minions.get_minion` | `src/cortex/api/routes/minions.py:76` |
| `MinionResponse` | entity | `src.cortex.api.schemas.MinionResponse` | `src/cortex/api/schemas.py:162` |
| `get_api_key` | symbol | `src.cortex.api.auth.get_api_key` | `src/cortex/api/auth.py:42` |
| `CortexApi` | external | `mobile/lib/src/api/cortex_api.dart` | `mobile/lib/src/api/cortex_api.dart:51` |
| `HttpCortexApi` | external | `mobile/lib/src/api/cortex_api.dart` | `mobile/lib/src/api/cortex_api.dart:115` |
| `Minion` | external | `mobile/lib/src/api/models.dart` | `mobile/lib/src/api/models.dart:290` |
| `MinionsController` | external | `mobile/lib/src/state/providers.dart` | `mobile/lib/src/state/providers.dart:294` |
| `MinionDetailController` | external | `mobile/lib/src/state/providers.dart` | `mobile/lib/src/state/providers.dart:338` |
| `MinionsScreen` | external | `mobile/lib/src/ui/minions_screen.dart` | `mobile/lib/src/ui/minions_screen.dart:48` |
| `MinionTile` | external | `mobile/lib/src/ui/minions_screen.dart` | `mobile/lib/src/ui/minions_screen.dart:152` |
| `MinionDetailScreen` | external | `mobile/lib/src/ui/minions_screen.dart` | `mobile/lib/src/ui/minions_screen.dart:225` |
| `StatusScreen` | external | `mobile/lib/src/ui/status_screen.dart` | `mobile/lib/src/ui/status_screen.dart:22` |
| `MinionsEntry` | external | `mobile/lib/src/ui/status_screen.dart` | `mobile/lib/src/ui/status_screen.dart:189` |
| `Postgres` | external | `migrations/005_api_and_minions.sql` | `migrations/005_api_and_minions.sql:17` |

The Dart rows carry kind `external` on purpose: the vendored model checkers read
the **Python** facts adapter (`guards/model_facts_python.py`), and the
repository keeps no `docs/models/facts.json` (`docs/specs/guards-ci.md` §
"Facts source"). `Code` names the real file so `guards/check_model.py --gate`
verifies it exists, and `Source` is the usual `path:line` of the entry point.
The server rows (`MinionsAPI`, `MinionDetailAPI`, `MinionResponse`,
`get_api_key`) resolve against the Python facts; `Postgres` is the existing
`minions` table in migration 005, read by the route, not created or changed by
this feature.

## Flow

```mermaid
flowchart LR
  Owner --> StatusScreen
  StatusScreen --> MinionsEntry
  MinionsEntry -->|"tap: Navigator.push"| MinionsScreen
  MinionsScreen -->|"watch minionsProvider"| MinionsController
  MinionsController -->|"listMinions()"| CortexApi
  CortexApi --> HttpCortexApi
  HttpCortexApi -->|"GET /admin/minions"| MinionsAPI
  MinionsAPI --> get_api_key
  MinionsAPI -->|"SELECT ... ORDER BY registered_at DESC"| Postgres
  MinionsAPI -->|"200 rows"| MinionResponse
  MinionResponse -->|"Minion.fromJson (lenient)"| Minion
  Minion -->|"rows in server order"| MinionTile
  MinionsScreen -->|"401 / 500 / transport"| ListError["Error: server message + Try again"]
  MinionsScreen -->|"200 []"| ListEmpty["Empty: No minions registered"]
  MinionTile -->|"tap row"| MinionDetailScreen
  MinionDetailScreen -->|"open(id) / refresh(id)"| MinionDetailController
  MinionDetailController -->|"getMinion(id)"| CortexApi
  HttpCortexApi -->|"GET /admin/minions/<encoded id>"| MinionDetailAPI
  MinionDetailAPI -->|"404 not_found"| DetailMissing["Minion not found + Back to the list"]
  MinionDetailAPI -->|"200 detail"| MinionResponse
  MinionDetailAPI --> get_api_key
  MinionDetailAPI --> Postgres
  MinionDetailScreen -->|"nulls: unknown / never; Metadata only when non-empty"| DetailNulls["Detail rows"]
```

## Sequence

```mermaid
sequenceDiagram
  participant Owner
  participant StatusScreen
  participant MinionsEntry
  participant MinionsScreen
  participant MinionsController
  participant HttpCortexApi
  participant MinionsAPI
  participant Auth as get_api_key
  participant DB as Postgres
  participant Tile as MinionTile
  participant Detail as MinionDetailScreen
  participant DetailController as MinionDetailController
  participant DetailAPI as MinionDetailAPI

  Owner->>StatusScreen: open Status
  Note over StatusScreen: builds passively; no minions request (/health only)
  Owner->>MinionsEntry: tap Registered minions
  MinionsEntry->>MinionsScreen: Navigator.push
  MinionsScreen->>MinionsController: build -> listMinions()
  MinionsController->>HttpCortexApi: listMinions()
  HttpCortexApi->>MinionsAPI: GET {base}/admin/minions (bearer)
  MinionsAPI->>Auth: Depends(get_api_key)
  MinionsAPI->>DB: rows ORDER BY registered_at DESC
  MinionsAPI-->>HttpCortexApi: 200 MinionResponse list
  HttpCortexApi-->>MinionsController: List of Minion (lenient Minion.fromJson)
  MinionsController-->>MinionsScreen: AsyncData rows, empty or error
  MinionsScreen-->>Owner: rows in server order, or "No minions registered"
  Owner->>Tile: tap row
  Tile->>Detail: Navigator.push(minionId)
  Detail->>DetailController: open(minionId)
  DetailController->>HttpCortexApi: getMinion(id)
  HttpCortexApi->>DetailAPI: GET {base}/admin/minions/<encoded id> (bearer)
  DetailAPI->>DB: SELECT ... WHERE minion_id = $1
  alt row found
    DetailAPI-->>HttpCortexApi: 200 MinionResponse
  else row missing
    DetailAPI-->>HttpCortexApi: 404 not_found "Minion not found"
  end
  HttpCortexApi-->>DetailController: Minion or CortexApiException
  DetailController-->>Detail: state minion, notFound or error
  Owner->>Detail: refresh action / pull-to-refresh
  Detail->>DetailController: refresh(id)
  DetailController->>HttpCortexApi: getMinion(id) — one more GET
```

## State machines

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

The route derives `state` from the presence of `last_heartbeat_at`, so
`Online → Offline` does not occur while the row exists; the 5-minute
`list_active` window in `PostgresMinionRegistry` is not exposed by this route
(spec premise P3). The app shows the state word verbatim plus the last heartbeat
timestamp and never triggers a transition.

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|

No semantic delta from the design snapshot: every state, transition, flow step
and element above matches `docs/specs/mobile-minions.md` § `## Model`. The
mechanical differences are the model's home (this as-built file), the Elements
kinds (`external` for the Dart files and the `minions` table, because the code
facts adapter indexes Python only; the server routes, schema and auth symbol
resolve against the Python facts) and the as-built rows for the client seams
(`CortexApi`, `HttpCortexApi`, `Minion`, the two controllers, the screens and
`MinionsEntry`) that the spec's design-time elements table named without line
numbers.

## Notes

- **Read-only.** `CortexApi` gains only `listMinions()` and `getMinion(id)`,
  both GET; no minion write operation exists on the interface, neither screen
  renders a write control, and the token (`POST/DELETE
  /admin/minions/{id}/token`) and config (`POST /admin/minions/{id}/config`)
  routes are never called. No server route, schema, migration or dependency was
  added.
- **No polling.** There is no timer and no background refresh; the list and the
  detail load on open and re-fetch only on explicit pull, app-bar refresh or
  Try again. `/health` remains the only call the app makes on its own, and
  building Status issues no minions request.
- **Server wiring gap #257 is out of scope.** The composed app registers
  minions in the in-memory registry while the route reads the Postgres
  `minions` table (spec premise P4), so a fresh deployment returns `[]`; the
  surface renders the honest empty state (`No minions registered`) and the
  wiring fix stays a separate issue.
- **Device-unverified parts.** No Android device or live Cortex instance is
  attached in this environment: the widget behaviour is pinned against the
  shared fakes and a recording `MockClient` transport, the client/screen
  contracts by `tests/unit/test_mobile_minions_contract.py`, and the Kotlin-free
  UI by `flutter analyze`; live rendering on a device and a running server stay
  unverified, as recorded in `docs/specs/mobile-app.md`.
