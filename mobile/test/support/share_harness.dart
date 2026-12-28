/// Fixtures, finders and the pump/deliver harness shared by the share tests.
///
/// Deliberately feature-free: it imports no `share.dart`, `share_intent.dart`
/// or `share_intake.dart`, so `share_demo_test.dart` keeps compiling and
/// running against the pre-feature tree over the `cortex/share` channel alone.
library;

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fakes.dart';

/// The real URL with a query and a fragment: the share keeps every byte.
const String sharedUrl = 'https://example.com/notes/on-memory?ref=share#top';

/// The pairing a paired test starts with.
const Pairing testPairing = Pairing(
  baseUrl: 'http://10.0.2.2:8000',
  token: 'ctx_test',
);

/// The health a successful connection test answers with.
const Health testHealth = Health(
  status: 'healthy',
  components: <String, HealthComponent>{
    'database': HealthComponent(name: 'database', status: 'healthy', latencyMs: 2.5),
    'mqtt': HealthComponent(name: 'mqtt', status: 'unknown'),
  },
  version: '0.1.0',
);

/// The composer's text field, scoped to the Chat screen.
Finder composerField() => find.descendant(
      of: find.byType(ChatScreen),
      matching: find.byType(TextField),
    );

/// The send button, which carries a tooltip and its own semantics label.
Finder sendButtonFinder() => find
    .ancestor(of: find.byTooltip('Send message'), matching: find.byType(IconButton))
    .first;

/// The real app with a fake API, pairing store and connection test.
///
/// Each test supplies how its share is staged through [stage]: the prefill
/// tests set a `FakeSharePlatform` payload, the demo sets the channel's.
class ShareHarness {
  ShareHarness(this.tester, this.api, this._stage, this._deliverFrames);

  final WidgetTester tester;
  final FakeCortexApi api;
  final void Function(Map<Object?, Object?> payload) _stage;
  final int _deliverFrames;

  static Future<ShareHarness> pump(
    WidgetTester tester, {
    PairingStore? store,
    FakeCortexApi? api,
    List<Override> overrides = const <Override>[],
    void Function(Map<Object?, Object?> payload)? stage,
    int deliverFrames = 10,
  }) async {
    final fakeApi = api ?? FakeCortexApi();
    tester.view.physicalSize = const Size(420, 880);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      ProviderScope(
        key: UniqueKey(),
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(
            store ?? MemoryPairingStore(testPairing),
          ),
          cortexApiProvider.overrideWithValue(fakeApi),
          connectionTesterProvider.overrideWithValue(
            (url, token) async => testHealth,
          ),
          ...overrides,
        ],
        child: const CortexApp(),
      ),
    );
    await pumpFrames(tester, frames: 8);
    return ShareHarness(
      tester,
      fakeApi,
      stage ?? (payload) {},
      deliverFrames,
    );
  }

  /// Simulate the share sheet: native holds a payload, the app resumes.
  Future<void> deliver(Map<Object?, Object?> payload) async {
    _stage(payload);
    // A real resume follows a pause; the scheduler ignores a repeated state.
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpFrames(tester, frames: _deliverFrames);
  }
}
