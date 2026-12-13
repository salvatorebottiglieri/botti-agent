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
