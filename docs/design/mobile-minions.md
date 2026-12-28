# Program design — read-only minions surface

> Not a source of truth: the behaviour is specified by issue #256,
> [`docs/specs/mobile-minions.md`](../specs/mobile-minions.md) (decisions, product review, model) and
> [`docs/adr/0032-flutter-mobile-client.md`](../adr/0032-flutter-mobile-client.md). This file owns
> only the shapes for the change — call stacks, signatures, exits and the frontier — and expires
> when the implementation lands.

Feature: `mobile-minions` · Tracker: #256 (ticket #270) · Branch: `feat-256-mobile-minions`

## Why

The Android app shows Chat, Sessions, Goals and Status, but nothing about the minions registered
with Cortex. One vertical slice (#270) adds a read-only surface: a passive entry on Status, a list
screen (loading, empty, error, rows with id, type, version, state and last seen), a detail screen
(id, type, version, state, registered, last heartbeat, last known IP, metadata when non-empty, 404
"Minion not found"), manual refresh only, and a read-only boundary proven by tests. It consumes the
shipped `GET /admin/minions` and `GET /admin/minions/{minion_id}` routes (the pairing token already
reaches them: same flat bearer auth, no scopes). No server change, no dependency, no migration.

## Shape

- **Two read methods on the one client seam.** `CortexApi` gains `listMinions()` and
  `getMinion(String minionId)`; `HttpCortexApi` implements both through the existing `_getJson`
  helper (base-path prefix `_uri`, bearer header, `_errorFrom` envelope unwrapping), and
  `FakeCortexApi` in tests answers from in-memory lists. The detail path is
  `admin/minions/${Uri.encodeComponent(minionId)}` because the route uses a `{minion_id:path}`
  converter. No minion write method is added anywhere.
- **A lenient `Minion` model.** `mobile/lib/src/api/models.dart` gains `Minion` parsed with the
  existing `_str` / `_strOrNull` / `_date` helpers: `minionId`, `minionType`, `minionVersion?`,
  `state` (default `unknown`), `registeredAt?`, `lastHeartbeatAt?`, `lastKnownIp?`, `metadata`
  (map, default empty). The response's `id` UUID is not modelled (navigation uses `minion_id`),
  unknown keys are ignored, and a missing field never crashes a screen.
- **Two providers, no timer.** `providers.dart` gains `minionsProvider`
  (`AsyncNotifierProvider<MinionsController, List<Minion>>`, `build` → `listMinions()`, `refresh`
  → loading + `AsyncValue.guard`) and `minionDetailProvider`
  (`NotifierProvider<MinionDetailController, MinionDetailState>`, `open(id)` / `refresh(id)` via a
  private `_load`). `MinionDetailState` carries `minion`, `loading`, `error`, `notFound`; a 404
  sets `notFound` from `CortexApiException.isNotFound`, other failures store the message; the
  controller checks `ref.mounted` before every state write and has no polling timer.
- **One new UI file, `minions_screen.dart`.** `MinionsScreen` (list: spinner, error empty state
  with Try again, empty state "No minions registered" with Try again, rows in server order via
  `MinionTile`, a read-only footnote), `MinionTile` (dot + state word, id in mono, "type · vX" or
  "type · version unknown", last seen relative or "never"; semantics label; tap pushes detail)
  and `MinionDetailScreen` (captures the controller before `dispose`, opens on init, renders the
  state banner, Identity / Timeline / Metadata cards with null fallbacks "unknown"/"never", 404 as
  `CortexEmptyState` with "Back to the list", other errors with Try again; refresh action and
  pull-to-refresh).
- **Status gets a passive entry.** A private `_MinionsEntry` card sits between Components and
  Appearance; it makes no request when Status builds and pushes `MinionsScreen` on tap, so `/health`
  stays the only call the app makes without the user starting it (the shell is an `IndexedStack`
  that builds all four screens at startup).
- **State is opaque, colours are mapped in the UI.** `state` is shown verbatim; `online` maps to
  `colors.success`, everything else (`offline`, `unknown`, anything) to `colors.neutral`; the word
  is always shown beside the dot, never colour alone. Null fallbacks: version → "unknown",
  last heartbeat → "never", last known IP → "unknown", missing/bad registered date → "unknown".
- **Metadata only on detail, only when non-empty.** `key: value` rows; a non-String value is
  rendered as compact JSON (`jsonEncode`). The list never shows metadata.
- **Read-only boundary is structural and tested.** `CortexApi` exposes no minion write operation;
  neither screen renders a write control; `api_client_test.dart` records the transport and asserts
  every minions request is a GET under `/admin/minions` with no `/token` or `/config` path, and
  `minions_test.dart` asserts no write affordance exists.
- **No server, dependency or migration change.** `docs/specs/mobile-app.md` § "Not done" loses the
  minions line in the same delivery; the server-side wiring gap is #257 and stays separate.

## Call stack

```diff
 main() -> CortexApp -> HomeShell (IndexedStack builds all four tabs)
   StatusScreen.build
+    _MinionsEntry().onTap
+      Navigator.push(MinionsScreen)
+        MinionsScreen.build
+          ref.watch(minionsProvider)
+            MinionsController.build
+              CortexApi.listMinions                  # GET /admin/minions
+                HttpCortexApi._getJson('admin/minions')
+                  Minion.fromJson per row            # lenient, list order preserved
+            MinionsScreen._body
+              loading -> CircularProgressIndicator
+              error   -> CortexEmptyState(error, Try again -> MinionsController.refresh)
+              empty   -> CortexEmptyState(idle, 'No minions registered', Try again)
+              rows    -> MinionTile(minion) per row
+                MinionTile.build
+                  tap -> Navigator.push(MinionDetailScreen(minionId))
+                    MinionDetailScreen.initState
+                      microtask -> MinionDetailController.open(id)
+                        state = loading
+                        MinionDetailController._load(id)
+                          CortexApi.getMinion(id)    # GET /admin/minions/<encoded id>
+                            HttpCortexApi._getJson('admin/minions/<encoded>')
+                              Minion.fromJson
+                          success -> state = MinionDetailState(minion)
+                          404     -> state = error + notFound  -> 'Minion not found' + Back
+                          other   -> state = error             -> message + Try again
+          refresh action / pull-to-refresh / Try again -> MinionsController.refresh
+              state = loading
+              AsyncValue.guard(listMinions)
```

## File tree

```diff
 mobile
 ├── lib/src
 │   ├── api
 │   │   ├── models.dart                    # MODIFIED — Minion + Minion.fromJson
 │   │   └── cortex_api.dart                # MODIFIED — CortexApi + HttpCortexApi listMinions/getMinion
 │   ├── state
 │   │   └── providers.dart                 # MODIFIED — minionsProvider, MinionsController, MinionDetailState, minionDetailProvider
 │   └── ui
 │       ├── minions_screen.dart            # NEW — MinionsScreen, MinionTile, MinionDetailScreen, helpers
 │       └── status_screen.dart             # MODIFIED — _MinionsEntry between Components and Appearance
 └── test
     ├── api_client_test.dart               # MODIFIED — routes, encoding, envelopes, GET-only guard
     ├── minions_test.dart                  # NEW — Status entry, list/detail states, 404, long content, read-only
     └── support/fakes.dart                 # MODIFIED — FakeCortexApi listMinions/getMinion + hooks
 docs
 ├── specs/mobile-app.md                    # MODIFIED — "Not done" minions line removed
 └── models/mobile-minions.md              # NEW (phase 6) — as-built feature model
```

## Premises

- **Premise**: the client builds every route as `$prefix/$path` with the same bearer header, so
  `_getJson('admin/minions')` reaches the admin route under a base path and needs no new transport
  code.
  - verdict: confirmed
  - evidence: `mobile/lib/src/api/cortex_api.dart:117-128` (`_headers`, `_uri`), `:240-250`
    (`_getJson`), `:146-153` (the `listSessions` shape this mirrors).
- **Premise**: a non-2xx answer is already a `CortexApiException` with `statusCode`, `code` and
  `message` unwrapped from FastAPI's nested `detail`, and `isNotFound` is `statusCode == 404`; a
  transport failure has no status.
  - verdict: confirmed
  - evidence: `mobile/lib/src/api/cortex_api.dart:15-28` (`CortexApiException`), `:252-305`
    (`_request`, `_errorFrom`); the minion route emits `{"error":"not_found","detail":"Minion not
    found"}` at `src/cortex/api/routes/minions.py:97`.
- **Premise**: `CortexApi` has exactly two implementations — `HttpCortexApi` and the test
  `FakeCortexApi` — so both grow the two read methods and existing tests compile with default
  answers.
  - verdict: confirmed
  - evidence: `grep -rn "implements CortexApi" mobile` → `cortex_api.dart:82`,
    `test/support/fakes.dart:36` (spec P8).
- **Premise**: `StatusScreen` builds inside an `IndexedStack` with the other three tabs, so a card
  that fetched on build would add a spontaneous call and break "`/health` is the only call the app
  makes on its own"; the entry must be a passive navigation card.
  - verdict: confirmed
  - evidence: `mobile/lib/src/ui/home_shell.dart:55-62`;
    `docs/specs/mobile-app.md` § "Errors, offline, and what the app does not do".
- **Premise**: the goal detail screen is the precedent for a detail screen that opens from a list
  tile, captures its controller before `dispose`, and places its content in a `ListView` inside a
  `RefreshIndicator`; a simpler no-poll `Notifier` state is the closest fit for minions.
  - verdict: confirmed
  - evidence: `mobile/lib/src/ui/goals_screen.dart:166-215`
    (`_GoalDetailScreenState`), `mobile/lib/src/state/providers.dart:227-299`
    (`GoalDetailController`).
- **Premise**: `CortexEmptyState` already renders the mascot, title, body and one action, and
  `formatRelative` returns `unknown` for `null`, so the "never" wording for a missing heartbeat and
  the "unknown" wording for the other nullables are a local helper in `minions_screen.dart`, not a
  change to `format.dart` (sessions already rely on `formatRelative`).
  - verdict: confirmed
  - evidence: `mobile/lib/design/components.dart:201-244`; `mobile/lib/src/ui/format.dart:13-20`;
    `mobile/lib/src/ui/sessions_screen.dart:101,121`.
- **Premise**: the design-system guard scans every `lib/` Dart file outside `lib/design/` for raw
  construction numbers, so the new screen takes every spacing/radius/icon size from `CortexSpace` /
  `CortexRadius` / `CortexType`.
  - verdict: confirmed
  - evidence: `mobile/test/design_system_test.dart:30-51,134-165`.
- **Premise**: the backend route applies no role/scope check — the pairing token can read both
  routes — and the response is `MinionResponse` with `state` derived from the presence of
  `last_heartbeat_at` and a nullable `minion_version`.
  - verdict: confirmed
  - evidence: spec premises P1/P2/P3/P5 (`docs/specs/mobile-minions.md`), live probe output there;
    `src/cortex/api/routes/minions.py:29-117`, `src/cortex/api/schemas.py:161-172`.

## Type signatures

### Dart (`mobile/lib/`)

```dart
// mobile/lib/src/api/models.dart — MODIFIED
/// One minion row (`/admin/minions`, `/admin/minions/{id}`).
class Minion {
  const Minion({
    required this.minionId,
    required this.minionType,
    required this.state,
    this.minionVersion,
    this.registeredAt,
    this.lastHeartbeatAt,
    this.lastKnownIp,
    this.metadata = const <String, dynamic>{},
  });

  factory Minion.fromJson(Map<String, dynamic> json);

  final String minionId;
  final String minionType;
  final String? minionVersion;
  final String state;                 // verbatim server word; default 'unknown'
  final DateTime? registeredAt;
  final DateTime? lastHeartbeatAt;
  final String? lastKnownIp;
  final Map<String, dynamic> metadata;
}

// mobile/lib/src/api/cortex_api.dart — MODIFIED
abstract interface class CortexApi {
  // ...existing calls unchanged...
  Future<List<Minion>> listMinions();          // GET /admin/minions
  Future<Minion> getMinion(String minionId);   // GET /admin/minions/<encoded id>
}

class HttpCortexApi implements CortexApi {
  // ...existing calls unchanged...
  @override
  Future<List<Minion>> listMinions();
  @override
  Future<Minion> getMinion(String minionId);
}

// mobile/lib/src/state/providers.dart — MODIFIED
final AsyncNotifierProvider<MinionsController, List<Minion>> minionsProvider;

class MinionsController extends AsyncNotifier<List<Minion>> {
  @override
  Future<List<Minion>> build();       // cortexApi.listMinions()
  Future<void> refresh();             // loading -> AsyncValue.guard(listMinions)
}

class MinionDetailState {
  const MinionDetailState({
    this.minion,
    this.loading = false,
    this.error,
    this.notFound = false,
  });
  final Minion? minion;
  final bool loading;
  final String? error;
  final bool notFound;
  MinionDetailState copyWith({Minion? minion, bool? loading, String? error, bool? notFound});
}

final NotifierProvider<MinionDetailController, MinionDetailState> minionDetailProvider;

class MinionDetailController extends Notifier<MinionDetailState> {
  @override
  MinionDetailState build();          // const MinionDetailState()
  Future<void> open(String minionId);    // loading state, then _load
  Future<void> refresh(String minionId); // reload keeping the visible minion
  Future<void> _load(String minionId);   // cortexApi.getMinion; 404 -> notFound; other -> error
}

// mobile/lib/src/ui/minions_screen.dart — NEW
class MinionsScreen extends ConsumerWidget {
  const MinionsScreen({super.key});
  Widget _body(BuildContext context, WidgetRef ref, AsyncValue<List<Minion>> minions);
}

class MinionTile extends StatelessWidget {
  const MinionTile({required this.minion, super.key});
  final Minion minion;
}

class MinionDetailScreen extends ConsumerStatefulWidget {
  const MinionDetailScreen({required this.minionId, super.key});
  final String minionId;
}
// _MinionDetailScreenState: captures MinionDetailController before dispose; initState opens via
// microtask; refresh action and RefreshIndicator call refresh(minionId); 404 -> CortexEmptyState
// 'Minion not found' with 'Back to the list'; other error -> CortexEmptyState with 'Try again'.

// mobile/lib/src/ui/status_screen.dart — MODIFIED (private widget inserted in the ListView)
class _MinionsEntry extends StatelessWidget {
  const _MinionsEntry();
  // Card: 'Registered minions' + subtitle + chevron; onTap pushes const MinionsScreen().
}

// mobile/test/support/fakes.dart — MODIFIED
class FakeCortexApi implements CortexApi {
  List<Minion> minions = const <Minion>[];
  Minion? minionDetail;
  CortexApiException? minionsError;
  CortexApiException? minionDetailError;
  final List<String> requestedMinions = <String>[];
  @override
  Future<List<Minion>> listMinions();
  @override
  Future<Minion> getMinion(String minionId);
}
```

### Machine part

```json design
{
  "feature": "mobile-minions",
  "call_stack": {
    "name": "StatusScreen._MinionsEntry -> MinionsScreen -> MinionDetailScreen",
    "note": "read-only path from the Status card to the two GET routes; no write anywhere",
    "children": [
      {
        "name": "_MinionsEntry.build",
        "note": "passive card between Components and Appearance; pushes MinionsScreen on tap",
        "children": [
          {
            "name": "MinionsScreen.build",
            "note": "watches minionsProvider; refresh action calls refresh()",
            "children": [
              {
                "name": "MinionsController.build",
                "note": "first read of GET /admin/minions",
                "children": [
                  {
                    "name": "HttpCortexApi.listMinions",
                    "note": "_getJson('admin/minions') -> rows in server order",
                    "children": [
                      {"name": "Minion.fromJson", "note": "lenient row mapping", "children": []}
                    ]
                  }
                ]
              },
              {
                "name": "MinionsController.refresh",
                "note": "pull-to-refresh / app bar / Try again",
                "children": [
                  {"name": "HttpCortexApi.listMinions", "note": "same GET", "children": []}
                ]
              },
              {
                "name": "MinionTile.build",
                "note": "rows or empty state; tap pushes the detail",
                "children": [
                  {
                    "name": "MinionDetailScreen.initState",
                    "note": "microtask open(minionId); captures controller before dispose",
                    "children": [
                      {
                        "name": "MinionDetailController._load",
                        "note": "open/refresh; ref.mounted guard before write",
                        "children": [
                          {
                            "name": "HttpCortexApi.getMinion",
                            "note": "_getJson('admin/minions/<encoded>')",
                            "children": [
                              {"name": "Minion.fromJson", "note": "lenient detail mapping", "children": []}
                            ]
                          }
                        ]
                      }
                    ]
                  }
                ]
              }
            ]
          }
        ]
      }
    ]
  },
  "file_tree": [
    {"kind": "mod", "path": "mobile/lib/src/api/models.dart", "note": "Minion + Minion.fromJson"},
    {"kind": "mod", "path": "mobile/lib/src/api/cortex_api.dart", "note": "listMinions/getMinion on CortexApi and HttpCortexApi"},
    {"kind": "mod", "path": "mobile/lib/src/state/providers.dart", "note": "minionsProvider, MinionsController, MinionDetailState, minionDetailProvider, MinionDetailController"},
    {"kind": "add", "path": "mobile/lib/src/ui/minions_screen.dart", "note": "MinionsScreen, MinionTile, MinionDetailScreen, null/last-seen helpers"},
    {"kind": "mod", "path": "mobile/lib/src/ui/status_screen.dart", "note": "_MinionsEntry card between Components and Appearance"},
    {"kind": "mod", "path": "mobile/test/support/fakes.dart", "note": "FakeCortexApi listMinions/getMinion + hooks and requested ids"},
    {"kind": "mod", "path": "mobile/test/api_client_test.dart", "note": "URLs, encoding, envelopes, GET-only read-only guard"},
    {"kind": "add", "path": "mobile/test/minions_test.dart", "note": "Status entry (no fetch), list/detail states, 404, long content, no write controls"},
    {"kind": "mod", "path": "docs/specs/mobile-app.md", "note": "remove the minions line from Not done"},
    {"kind": "add", "path": "docs/models/mobile-minions.md", "note": "as-built feature model (phase 6)"}
  ],
  "signatures": [
    {
      "module": "mobile/lib/src/api/models.dart",
      "language": "dart",
      "code": "class Minion {\n  const Minion({\n    required this.minionId,\n    required this.minionType,\n    required this.state,\n    this.minionVersion,\n    this.registeredAt,\n    this.lastHeartbeatAt,\n    this.lastKnownIp,\n    this.metadata = const <String, dynamic>{},\n  });\n\n  factory Minion.fromJson(Map<String, dynamic> json);\n\n  final String minionId;\n  final String minionType;\n  final String? minionVersion;\n  final String state;\n  final DateTime? registeredAt;\n  final DateTime? lastHeartbeatAt;\n  final String? lastKnownIp;\n  final Map<String, dynamic> metadata;\n}"
    },
    {
      "module": "mobile/lib/src/api/cortex_api.dart",
      "language": "dart",
      "code": "abstract interface class CortexApi {\n  Future<List<Minion>> listMinions();\n  Future<Minion> getMinion(String minionId);\n}\n\nclass HttpCortexApi implements CortexApi {\n  @override\n  Future<List<Minion>> listMinions();\n  @override\n  Future<Minion> getMinion(String minionId);\n}"
    },
    {
      "module": "mobile/lib/src/state/providers.dart",
      "language": "dart",
      "code": "final AsyncNotifierProvider<MinionsController, List<Minion>> minionsProvider;\n\nclass MinionsController extends AsyncNotifier<List<Minion>> {\n  @override\n  Future<List<Minion>> build();\n  Future<void> refresh();\n}\n\nclass MinionDetailState {\n  const MinionDetailState({this.minion, this.loading = false, this.error, this.notFound = false});\n  final Minion? minion;\n  final bool loading;\n  final String? error;\n  final bool notFound;\n  MinionDetailState copyWith({Minion? minion, bool? loading, String? error, bool? notFound});\n}\n\nfinal NotifierProvider<MinionDetailController, MinionDetailState> minionDetailProvider;\n\nclass MinionDetailController extends Notifier<MinionDetailState> {\n  @override\n  MinionDetailState build();\n  Future<void> open(String minionId);\n  Future<void> refresh(String minionId);\n  Future<void> _load(String minionId);\n}"
    },
    {
      "module": "mobile/lib/src/ui/minions_screen.dart",
      "language": "dart",
      "code": "class MinionsScreen extends ConsumerWidget {\n  const MinionsScreen({super.key});\n  Widget _body(BuildContext context, WidgetRef ref, AsyncValue<List<Minion>> minions);\n}\n\nclass MinionTile extends StatelessWidget {\n  const MinionTile({required this.minion, super.key});\n  final Minion minion;\n}\n\nclass MinionDetailScreen extends ConsumerStatefulWidget {\n  const MinionDetailScreen({required this.minionId, super.key});\n  final String minionId;\n}"
    },
    {
      "module": "mobile/lib/src/ui/status_screen.dart",
      "language": "dart",
      "code": "class _MinionsEntry extends StatelessWidget {\n  const _MinionsEntry();\n}"
    },
    {
      "module": "mobile/test/support/fakes.dart",
      "language": "dart",
      "code": "class FakeCortexApi implements CortexApi {\n  List<Minion> minions = const <Minion>[];\n  Minion? minionDetail;\n  CortexApiException? minionsError;\n  CortexApiException? minionDetailError;\n  final List<String> requestedMinions = <String>[];\n  @override\n  Future<List<Minion>> listMinions();\n  @override\n  Future<Minion> getMinion(String minionId);\n}"
    }
  ],
  "data_flow": {
    "nodes": [
      {"id": "mobile/lib/src/api/models.dart Minion fromJson", "kind": "add", "module": "mobile/lib/src/api/models.dart"},
      {"id": "mobile/lib/src/api/cortex_api.dart HttpCortexApi listMinions", "kind": "add", "module": "mobile/lib/src/api/cortex_api.dart"},
      {"id": "mobile/lib/src/api/cortex_api.dart HttpCortexApi getMinion", "kind": "add", "module": "mobile/lib/src/api/cortex_api.dart"},
      {"id": "mobile/lib/src/state/providers.dart MinionsController build", "kind": "add", "module": "mobile/lib/src/state/providers.dart"},
      {"id": "mobile/lib/src/state/providers.dart MinionsController refresh", "kind": "add", "module": "mobile/lib/src/state/providers.dart"},
      {"id": "mobile/lib/src/state/providers.dart MinionDetailController load", "kind": "add", "module": "mobile/lib/src/state/providers.dart"},
      {"id": "mobile/lib/src/ui/minions_screen.dart MinionsScreen build", "kind": "add", "module": "mobile/lib/src/ui/minions_screen.dart"},
      {"id": "mobile/lib/src/ui/minions_screen.dart MinionTile build", "kind": "add", "module": "mobile/lib/src/ui/minions_screen.dart"},
      {"id": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen initState", "kind": "add", "module": "mobile/lib/src/ui/minions_screen.dart"},
      {"id": "mobile/lib/src/ui/status_screen.dart MinionsEntry build", "kind": "add", "module": "mobile/lib/src/ui/status_screen.dart"}
    ],
    "edges": [
      {"from": "mobile/lib/src/state/providers.dart MinionsController build", "to": "mobile/lib/src/api/cortex_api.dart HttpCortexApi listMinions"},
      {"from": "mobile/lib/src/state/providers.dart MinionsController refresh", "to": "mobile/lib/src/api/cortex_api.dart HttpCortexApi listMinions"},
      {"from": "mobile/lib/src/state/providers.dart MinionDetailController load", "to": "mobile/lib/src/api/cortex_api.dart HttpCortexApi getMinion"},
      {"from": "mobile/lib/src/api/cortex_api.dart HttpCortexApi listMinions", "to": "mobile/lib/src/api/models.dart Minion fromJson"},
      {"from": "mobile/lib/src/api/cortex_api.dart HttpCortexApi getMinion", "to": "mobile/lib/src/api/models.dart Minion fromJson"},
      {"from": "mobile/lib/src/ui/minions_screen.dart MinionsScreen build", "to": "mobile/lib/src/state/providers.dart MinionsController build"},
      {"from": "mobile/lib/src/ui/minions_screen.dart MinionsScreen build", "to": "mobile/lib/src/state/providers.dart MinionsController refresh"},
      {"from": "mobile/lib/src/ui/minions_screen.dart MinionTile build", "to": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen initState"},
      {"from": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen initState", "to": "mobile/lib/src/state/providers.dart MinionDetailController load"},
      {"from": "mobile/lib/src/ui/status_screen.dart MinionsEntry build", "to": "mobile/lib/src/ui/minions_screen.dart MinionsScreen build"}
    ]
  },
  "contracts": [
    {
      "site": "mobile/lib/src/state/providers.dart MinionsController build",
      "callee": "mobile/lib/src/api/cortex_api.dart HttpCortexApi listMinions",
      "exits": [
        {"kind": "returns", "type": "Future<List<Minion>> — the server's rows in server order -> AsyncData", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: data branch renders MinionTile rows"},
        {"kind": "absent", "type": "empty JSON array -> AsyncData([]) (not an error)", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: empty branch renders 'No minions registered' + Try again"},
        {"kind": "raises", "type": "never to the widget — a failed future lands in AsyncValue.guard as AsyncError", "handled_at": "mobile/lib/src/state/providers.dart MinionsController.build: AsyncNotifier.build stores errors in AsyncValue; MinionsScreen error branch shows e.message + Try again"},
        {"kind": "effect", "type": "one GET {base}/admin/minions with the bearer header; no write", "handled_at": null}
      ],
      "residual": "HttpCortexApi._request normalizes transport errors, the 20 s timeout, HTTP 401/500 and non-JSON bodies into CortexApiException; a non-List body raises TypeError inside listMinions and is captured by the AsyncValue error state too. Nothing is written."
    },
    {
      "site": "mobile/lib/src/state/providers.dart MinionsController refresh",
      "callee": "mobile/lib/src/api/cortex_api.dart HttpCortexApi listMinions",
      "exits": [
        {"kind": "returns", "type": "state = AsyncData(List<Minion>) with the new rows in server order", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: rebuilt rows (or empty state)"},
        {"kind": "absent", "type": "empty JSON array -> AsyncData([]) after a refresh", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: empty branch renders 'No minions registered' + Try again"},
        {"kind": "raises", "type": "CortexApiException -> AsyncValue.guard stores AsyncError", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: error branch renders the server message + Try again"},
        {"kind": "effect", "type": "state passes through AsyncLoading (spinner), then one GET {base}/admin/minions", "handled_at": null}
      ],
      "residual": "Same normalization of transport/timeout/HTTP/decode failures as build(); no timer and no background poll is created by refresh."
    },
    {
      "site": "mobile/lib/src/state/providers.dart MinionDetailController load",
      "callee": "mobile/lib/src/api/cortex_api.dart HttpCortexApi getMinion",
      "exits": [
        {"kind": "returns", "type": "Minion for the id -> state = MinionDetailState(minion: minion)", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen: content branch renders the state banner, Identity, Timeline, Metadata"},
        {"kind": "absent", "type": "404 not_found -> CortexApiException.isNotFound -> state.notFound = true (no minion)", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen: notFound branch renders CortexEmptyState 'Minion not found' + 'Back to the list'"},
        {"kind": "raises", "type": "401/500/transport/bad JSON -> CortexApiException; any other error caught as text -> state.error", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen: error branch renders the message + Try again (or a banner when a minion is already shown)"},
        {"kind": "effect", "type": "one GET {base}/admin/minions/<Uri.encodeComponent(id)>; no write", "handled_at": null}
      ],
      "residual": "HttpCortexApi._request/_errorFrom normalize HTTP and decode failures into CortexApiException; the generic catch stores any other thrown object as error text. The controller checks ref.mounted before writing state, so a detail screen disposed mid-request leaves no dangling write."
    },
    {
      "site": "mobile/lib/src/api/cortex_api.dart HttpCortexApi listMinions",
      "callee": "mobile/lib/src/api/models.dart Minion fromJson",
      "exits": [
        {"kind": "returns", "type": "List<Minion> — one value per JSON row, unknown keys ignored", "handled_at": "mobile/lib/src/state/providers.dart MinionsController.build: result becomes AsyncData"},
        {"kind": "absent", "type": "missing optional fields -> null / state 'unknown' / empty metadata; non-map elements skipped by whereType", "handled_at": "mobile/lib/src/api/models.dart Minion.fromJson: default values are assigned, never thrown"},
        {"kind": "raises", "type": "never from Minion.fromJson (helpers accept Object?); a non-List body raises TypeError before parsing", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: the provider's AsyncError branch renders the error state"},
        {"kind": "effect", "type": "none (pure mapping)", "handled_at": null}
      ],
      "residual": "The payload shape is this repo's own route (src/cortex/api/routes/minions.py:29-68, schemas.py MinionResponse 161-172), not an external system; the field names are pinned by api_client_test.dart. Any cast failure on a malformed body reaches the screen as an AsyncError, not a crash."
    },
    {
      "site": "mobile/lib/src/api/cortex_api.dart HttpCortexApi getMinion",
      "callee": "mobile/lib/src/api/models.dart Minion fromJson",
      "exits": [
        {"kind": "returns", "type": "Minion built from the response JSON object", "handled_at": "mobile/lib/src/state/providers.dart MinionDetailController load: result becomes state.minion"},
        {"kind": "absent", "type": "missing optional fields -> null / 'unknown' / empty metadata; no field is required by the parser", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen: null fallbacks render 'unknown' / 'never'"},
        {"kind": "raises", "type": "TypeError when the body is not a JSON object/null; 404 never reaches the parser (_request throws CortexApiException first)", "handled_at": "mobile/lib/src/state/providers.dart MinionDetailController _load: generic catch stores the error; MinionDetailScreen shows Try again"},
        {"kind": "effect", "type": "none (pure mapping)", "handled_at": null}
      ],
      "residual": "Same in-repo contract as the list route; the 404 and error envelopes are pinned by api_client_test.dart against the route source (routes/minions.py:71-117)."
    },
    {
      "site": "mobile/lib/src/ui/minions_screen.dart MinionsScreen build",
      "callee": "mobile/lib/src/state/providers.dart MinionsController build",
      "exits": [
        {"kind": "returns", "type": "AsyncValue<List<Minion>> watched: data -> rows or empty state", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: rows branch builds MinionTile per row; empty branch builds CortexEmptyState"},
        {"kind": "absent", "type": "no value yet (loading) -> spinner, never the empty state", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: isLoading && !hasValue branch returns CircularProgressIndicator"},
        {"kind": "raises", "type": "never — the provider stores failures in AsyncValue; the widget renders message + Try again", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: hasError && !hasValue branch returns CortexEmptyState(error, Try again)"},
        {"kind": "effect", "type": "one GET /admin/minions when this screen is first built; nothing while Status alone is on screen", "handled_at": null}
      ],
      "residual": "A provider watch cannot throw synchronously; rebuilds follow AsyncValue transitions. The read-only footnote is static text, no call."
    },
    {
      "site": "mobile/lib/src/ui/minions_screen.dart MinionsScreen build",
      "callee": "mobile/lib/src/state/providers.dart MinionsController refresh",
      "exits": [
        {"kind": "returns", "type": "pull-to-refresh, app-bar refresh and Try again call refresh -> new rows/empty or an error state", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen: AppBar IconButton, RefreshIndicator.onRefresh and CortexEmptyState.onAction all call minionsProvider.notifier.refresh"},
        {"kind": "absent", "type": "a refresh while one is in flight replaces the state; no stale rows are shown while loading", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: isLoading branch shows the spinner"},
        {"kind": "raises", "type": "fails into AsyncError (guard) -> error branch message + Try again", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionsScreen._body: error branch returns CortexEmptyState(error, Try again)"},
        {"kind": "effect", "type": "one GET /admin/minions per explicit user action; no timer, no background poll", "handled_at": null}
      ],
      "residual": "RefreshIndicator completes when the guard finishes; a stalled transport ends at HttpCortexApi's 20 s timeout as CortexApiException('The server did not answer in time.') and lands in AsyncError."
    },
    {
      "site": "mobile/lib/src/ui/minions_screen.dart MinionTile build",
      "callee": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen initState",
      "exits": [
        {"kind": "returns", "type": "Navigator.push opens MinionDetailScreen(minionId: minion.minionId); back pops to the list", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionTile: InkWell.onTap pushes MaterialPageRoute(builder: (_) => MinionDetailScreen(minionId: minion.minionId))"},
        {"kind": "absent", "type": "no push until the tile is tapped", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionTile: navigation lives only in onTap"},
        {"kind": "raises", "type": "never — no I/O and no cast on a live context", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionTile: onTap only builds a route from the already-parsed minion"},
        {"kind": "effect", "type": "one route push; the detail screen's initState starts the detail fetch", "handled_at": null}
      ],
      "residual": "Navigator.push's Future completes on pop and is not awaited by the tile; the framework drops the tap if the pointer is cancelled before pointer-up."
    },
    {
      "site": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen initState",
      "callee": "mobile/lib/src/state/providers.dart MinionDetailController load",
      "exits": [
        {"kind": "returns", "type": "microtask open(id) -> loading state -> content when the load answers", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen: spinner while loading, content branch when minion != null"},
        {"kind": "absent", "type": "screen disposed before the answer -> ref.mounted in the controller skips the state write", "handled_at": "mobile/lib/src/state/providers.dart MinionDetailController _load: if (!ref.mounted) return before every state assignment"},
        {"kind": "raises", "type": "never thrown into the widget — the controller catches CortexApiException and generic errors into state.error", "handled_at": "mobile/lib/src/ui/minions_screen.dart MinionDetailScreen: error/notFound branches render CortexEmptyState"},
        {"kind": "effect", "type": "one GET /admin/minions/<encoded id> per open; app-bar refresh and pull-to-refresh call refresh(id)", "handled_at": null}
      ],
      "residual": "The controller is captured in the State before dispose (the goal detail pattern) and holds no timer, so no disposal callback is needed; the screen-scoped provider is read through ref.read in initState only."
    },
    {
      "site": "mobile/lib/src/ui/status_screen.dart MinionsEntry build",
      "callee": "mobile/lib/src/ui/minions_screen.dart MinionsScreen build",
      "exits": [
        {"kind": "returns", "type": "tapping the Status card pushes MinionsScreen; back returns to Status", "handled_at": "mobile/lib/src/ui/status_screen.dart _MinionsEntry: InkWell/ListTile onTap pushes MaterialPageRoute(builder: (_) => const MinionsScreen())"},
        {"kind": "absent", "type": "no push until tapped; building Status issues no minions request", "handled_at": "mobile/lib/src/ui/status_screen.dart _MinionsEntry: the card is stateless with no provider watch"},
        {"kind": "raises", "type": "never — a passive card with a route push on a live context", "handled_at": "mobile/lib/src/ui/status_screen.dart _MinionsEntry: no I/O and no cast"},
        {"kind": "effect", "type": "Status gains a card between Components and Appearance; no network call from the card itself", "handled_at": null}
      ],
      "residual": "The list's network call belongs to MinionsScreen's provider read once it is built; the card adds no provider to StatusScreen's build and leaves /health as the only automatic call."
    }
  ]
}
```

## Decision — the minions surface is a passive Status entry, read-only and manual-refresh only

- **Choice**: the surface lives behind a passive "Registered minions" card on the Status screen
  (after Components, before Appearance), keeping the four-tab navigation bar; the list and detail
  read only `GET /admin/minions` and `GET /admin/minions/{minion_id}`, refresh only on explicit
  user action (pull / app-bar / Try again), and expose no token or config action.
- **Alternatives rejected**: a fifth bottom-bar tab — changes the four-surface shell contract in
  `docs/specs/mobile-app.md` and crowds the bar for a secondary read-only screen; a tile in
  Goals/Sessions — wrong domain; a fetch on Status build — would add a spontaneous call and break
  "`/health` is the only call the app makes without the user starting it"; a polling timer on the
  detail — the minion state is a snapshot with no progress to follow, and the app's "no background
  polling" rule stays intact; a token/config action on the phone — a write path and policy surface
  the ticket puts out of scope and ADR-0032's "consumes, never extends".
- **Consequences**: Status behaves exactly as before plus one navigation card; the owner reads the
  minions contract as shipped (state verbatim, last heartbeat beside it, null version shown as
  "unknown"); an empty server answer renders an honest empty state (the server wiring gap is #257,
  separate and unfixed here); no server route, dependency or migration is added.
- **Owner sign-off**: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"
  (approved phase plan and review level; the ticket's "What to build" is the owner's own text: "A
  read-only minions surface in the app: the registered minions with type, version and status, and a
  detail view for one. At most a 'state' surface ... creating minion tokens or sending config stays
  in the CLI/admin page unless the owner asks for it", and "Out of scope: iOS, minion token/config
  writes").

## External fixtures

None. The two routes are this repo's own API (`src/cortex/api/routes/minions.py`,
`src/cortex/api/schemas.py`), pinned by client tests and their recorded HTTP stubs; the server is
never an external system, and `FakeCortexApi` is an internal test double behind the `CortexApi`
seam. No captured external sample or file exists, so there is no provenance entry to add to
`tests/fixtures/PROVENANCE.md`.

## Tests (the exits above are the list)

- **Client** (`mobile/test/api_client_test.dart`): `listMinions` issues `GET {base}/admin/minions`
  with the bearer header and parses a full row plus a row with null `minion_version`,
  `last_heartbeat_at`, `last_known_ip` and missing metadata; `getMinion` issues
  `GET {base}/admin/minions/<encoded id>` (an id with a space/slash is percent-encoded) and parses
  the detail; a 404 envelope becomes `CortexApiException(404, code: 'not_found', message: 'Minion
  not found')`; 401 → `unauthorized`; 500 → `internal_error`; base-path prefix preserved
  (`https://host/cortex` → `/cortex/admin/minions`); a recording transport proves every minions
  request is a GET and no path contains `/token` or `/config`.
- **Widgets** (`mobile/test/minions_test.dart`): Status shows the Minions card and building Status
  calls no `listMinions`; tapping opens the list; rows render id, type, version (or "version
  unknown"), state word with dot, last seen (relative or "never") in server order; empty state
  "No minions registered" with Try again; 401/transport error message with Try again re-fetching;
  pull-to-refresh and app-bar refresh call `listMinions` again; tapping a tile opens the detail and
  calls `getMinion(id)`; detail renders identity, timeline and metadata (omitted when empty), null
  fallbacks ("unknown" / "never"), 404 "Minion not found" with Back; text scale 2.0 at 320 dp
  without overflow; 48 dp targets; no write affordance on either screen.
- **Design system** (`mobile/test/design_system_test.dart`, unchanged): the new widget code keeps
  every spacing/radius/icon size a token, so the no-magic-numbers scan and contrast checks stay
  green.
- **Docs** (`docs/specs/mobile-app.md`): the "Not done" line naming the minions admin surface is
  removed in the implementation delivery; the parent contract's four-tab layout is unchanged.
