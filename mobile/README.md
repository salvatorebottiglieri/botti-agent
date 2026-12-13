# Cortex on Android

The Flutter client for Cortex: one turn of the agentic loop, watchable.

```bash
flutter pub get
flutter run
flutter analyze
flutter test
flutter build apk --release
```

The contract (API calls, SSE parsing rules, turn state model, design tokens,
consent-label rule) is [`docs/specs/mobile-app.md`](../docs/specs/mobile-app.md);
the decision behind it is
[ADR-0032](../docs/adr/0032-flutter-mobile-client.md).

Nothing is baked into the build: the base URL and the token are entered on the
pairing screen, the token stored in the Android keystore.

## Install it on a phone

Releases carry the APKs (`mobile-v*` tags on GitHub):

| File | For |
|---|---|
| `cortex-<version>-arm64-v8a.apk` | almost every phone of the last decade — download this one |
| `cortex-<version>-armeabi-v7a.apk` | 32-bit devices |
| `cortex-<version>-universal.apk` | when in doubt, and for emulators |

Open the release page on the phone and download the APK; Android asks once to
allow installs from that app (the file is signed, it just is not from Play).
Updating in place needs the same signing key, so keep
`mobile/android/key.properties` and `mobile/android/app/cortex-release.jks` —
they are gitignored. Lose them and the next update starts with an uninstall.

## Your Cortex over Tailscale

The phone does not need your LAN, only your tailnet.

1. On the machine that runs Cortex: `docker compose up -d --build`. Compose
   already publishes `8000` on every interface (`"8000:8000"`), so there is
   nothing to change.
2. Create a token for the phone: `uv run cortex token:create phone` (printed
   once).
3. Install Tailscale on the phone, same tailnet.
4. Pair with the machine's tailnet address — `http://100.x.y.z:8000`, or its
   MagicDNS name, `http://<machine>:8000`.

Sanity check from the phone's browser before pairing: `http://100.x.y.z:8000/health`
answers without a token. If it does not, the problem is the network, not the app.

The app allows cleartext because the tailnet already encrypts the link. For TLS
anyway: `tailscale serve --bg --https=8443 http://127.0.0.1:8000`, then pair with
`https://<machine>.<tailnet>.ts.net:8443`. A path prefix (`--set-path`) does not
work — the API's routes are absolute.

## Building a release

```bash
flutter build apk --release --split-per-abi   # arm64, armeabi-v7a, x86_64
flutter build apk --release                   # universal
gh release create mobile-vX.Y.Z --title "Cortex for Android X.Y.Z" \
  build/app/outputs/flutter-apk/app-arm64-v8a-release.apk \
  build/app/outputs/flutter-apk/app-armeabi-v7a-release.apk \
  build/app/outputs/flutter-apk/app-release.apk
```
