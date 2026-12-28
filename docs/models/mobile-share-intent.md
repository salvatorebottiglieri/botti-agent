---
feature: mobile-share-intent
area: mobile
entities: [PendingShare, Composer]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/252
---

# Model: mobile-share-intent

A share from another Android app, and how the shared text reaches the Cortex composer without
sending anything. The feature is #252; this model is the as-built snapshot of the design model in
[`docs/specs/mobile-share-intent.md`](../specs/mobile-share-intent.md) § `## Model`. Spec:
[`docs/specs/mobile-share-intent.md`](../specs/mobile-share-intent.md); design:
[`docs/design/mobile-share-intent.md`](../design/mobile-share-intent.md); decision:
[ADR-0032](../adr/0032-flutter-mobile-client.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `PendingShare` | yes — arrives from the activity, waits (possibly while the app is unpaired), consumed once by the composer | required, see [PendingShare](#pendingshare) |
| `Composer` | yes — empty, prefilled by a share, or a typed draft; cleared on send | required, see [Composer](#composer) |
| `Turn` | no — unchanged by this feature; its stream states are `docs/specs/mobile-app.md` § "Turning events into a turn" | — |
| `Pairing` | no — unchanged; the pending share merely waits on it | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `ShareSheet` | external | `mobile/android/app/src/main/AndroidManifest.xml` | the `ACTION_SEND` + `CATEGORY_DEFAULT` + `text/plain` filter on `MainActivity` |
| `MainActivity` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt` | `pendingShare`, `shareFrom`, `onNewIntent`, `registerShareChannel` |
| `ShareChannel` | external | `mobile/lib/src/platform/share_intent.dart` | `cortex/share` → `takeSharedContent`, the pure `sharedTextOf` gate |
| `PendingShare` | external | `mobile/lib/src/state/share.dart` | `pendingShareProvider` / `PendingShareController` (`drain`, `take`) |
| `ShareIntake` | external | `mobile/lib/src/ui/share_intake.dart` | drains at start and on `resumed` |
| `Composer` | external | `mobile/lib/src/ui/chat/chat_screen.dart` | `_consumeShare`, `_applySharedText` |
| `PairingNotice` | external | `mobile/lib/src/ui/pairing_screen.dart` | `_waitingNotice` (the info-tone `CortexBanner`) |
| `ChatController` | external | `mobile/lib/src/state/chat_controller.dart` | `clear()` on ended/idle; `send()` only from the Send button |

The rows carry kind `external` on purpose: the vendored model checkers read the **Python** facts
adapter (`guards/model_facts_python.py`), and the repository keeps no `docs/models/facts.json`
(`docs/specs/guards-ci.md` § "Facts source"). `Code` names the real file so
`guards/check_model.py --gate` verifies it exists; `guards/system_map.py` therefore lists this
feature with no server module and one `no-elements` finding, which is the truth — the Android
client is not a module of the server's import graph (`docs/specs/mobile-app.md`: a separate
client, consumer only).

## Flow

```mermaid
flowchart LR
    ShareSheet -->|ACTION_SEND text/plain| MainActivity
    MainActivity -->|start or resume| ShareIntake
    ShareIntake -->|takeSharedContent| ShareChannel
    ShareChannel -->|{mimeType, text}| PendingShare
    ShareChannel -->|not text/plain or blank| Drop[Ignored: composer untouched]
    PendingShare -->|paired| Composer
    PendingShare -->|unpaired| PairingNotice
    PairingNotice -->|paired| Composer
    Composer -->|Send pressed| ChatController
```

## Sequence

```mermaid
sequenceDiagram
    participant App as Sharing app
    participant OS as Android share sheet
    participant MainActivity
    participant ShareChannel as cortex/share
    participant ShareIntake
    participant PendingShare
    participant Composer
    participant ChatController

    App->>OS: ACTION_SEND text/plain
    OS->>MainActivity: intent (type, EXTRA_TEXT)
    MainActivity->>MainActivity: pendingShare = shareFrom(intent)
    Note over ShareIntake: app start or resume
    ShareIntake->>PendingShare: drain()
    PendingShare->>ShareChannel: takeSharedContent()
    ShareChannel-->>PendingShare: {mimeType, text} (native clears it)
    PendingShare->>PendingShare: sharedTextOf(payload)
    PendingShare-->>Composer: pending text
    Composer->>Composer: composer text, cursor at end, Chat tab
    Note over Composer: nothing is sent by the share
    Composer->>ChatController: send() — only on the user's Send
```

## State machines

### PendingShare

```mermaid
stateDiagram-v2
    %% PendingShare
    [*] --> Pending : ACTION_SEND drained from the activity
    Pending --> Pending : another share replaces it
    Pending --> Consumed : Composer takes it into the field
    Consumed --> [*]
```

While the app is unpaired there is no composer to take it: `PairingNotice` only watches the slot,
so the share stays `Pending` until pairing builds the shell.

### Composer

```mermaid
stateDiagram-v2
    %% Composer
    [*] --> Empty
    Empty --> Prefilled : share arrives
    Draft --> Prefilled : share arrives (replaces the draft)
    Empty --> Draft : user types
    Prefilled --> Draft : user edits
    Prefilled --> Empty : send()
    Draft --> Empty : send()
```

No transition leaves `Prefilled` except the user's own edit or `send()`: the share fills the field
and stops there.

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|

No semantic delta from the design snapshot: every state, transition, flow step and element above
matches `docs/specs/mobile-share-intent.md` § `## Model`. The two mechanical differences are the
model's home (as-built file) and the Elements kind, both explained above.

## Notes

- **What the share cannot do.** `ChatController.send` is reached only from the Send button and
  the keyboard's submit; the share path ends at the composer's `TextEditingValue`. That is why
  `Prefilled` has no transition to sent.
- **One consumer.** `Composer` is the only caller of `PendingShare.take()`; `PairingNotice` reads
  the slot (`ref.watch`) and never takes it, so a banner rebuild cannot swallow a share.
- **No server part.** No route, field or frame changed; `POST /chat/stream` carries the shared
  text as an ordinary message once the user sends it.
- **Device-unverified parts.** The Kotlin half (`MainActivity.shareFrom`, `onNewIntent`,
  `registerShareChannel`) has no Android test source set and is pinned from the repository files
  by `tests/unit/test_mobile_share_contract.py`; live share-sheet delivery and the resume ordering
  remain unverified without a device (recorded in the spec's *Out of scope*).
