/// The demo of the share intent (#252), driven from the Android side only:
/// the real app, the real `cortex/share` channel, and no feature imports — so
/// it runs against the pre-feature tree and goes red on its assertions.
library;

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:cortex_mobile/src/ui/home_shell.dart';
import 'package:cortex_mobile/src/ui/pairing_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

/// The real URL with a query and a fragment: the share keeps every byte.
const String _sharedUrl = 'https://example.com/notes/on-memory?ref=share#top';

const Pairing _pairing = Pairing(
  baseUrl: 'http://10.0.2.2:8000',
  token: 'ctx_test',
);

const Health _healthy = Health(
  status: 'healthy',
  components: <String, HealthComponent>{
    'database': HealthComponent(name: 'database', status: 'healthy', latencyMs: 2.5),
  },
  version: '0.1.0',
);

/// The Android side of `cortex/share`: holds a pending payload and answers it
/// once on `takeSharedContent`, the way `MainActivity` does.
class _ShareChannel {
  static const MethodChannel _channel = MethodChannel('cortex/share');

  final List<String> methods = <String>[];
  Map<Object?, Object?>? pending;

  void install() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(_channel, (call) async {
      methods.add(call.method);
      if (call.method != 'takeSharedContent') return null;
      final payload = pending;
      pending = null;
      return payload;
    });
    addTearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(_channel, null);
    });
  }
}

/// The composer's text field, scoped to the Chat screen.
Finder composerField() => find.descendant(
      of: find.byType(ChatScreen),
      matching: find.byType(TextField),
    );

/// The send button, which carries a tooltip and its own semantics label.
Finder sendButtonFinder() => find
    .ancestor(of: find.byTooltip('Send message'), matching: find.byType(IconButton))
    .first;

String composerText(WidgetTester tester) =>
    tester.widget<TextField>(composerField()).controller!.text;

bool sendEnabled(WidgetTester tester) =>
    tester.widget<IconButton>(sendButtonFinder()).onPressed != null;

String selectedTab(WidgetTester tester) {
  final bar = tester.widget<NavigationBar>(find.byType(NavigationBar));
  return (bar.destinations[bar.selectedIndex] as NavigationDestination).label;
}

/// The real app with a fake API and the mocked `cortex/share` channel.
class _Demo {
  _Demo(this.tester, this.api, this.channel);

  final WidgetTester tester;
  final FakeCortexApi api;
  final _ShareChannel channel;

  static Future<_Demo> pump(
    WidgetTester tester, {
    PairingStore? store,
    FakeCortexApi? api,
  }) async {
    final fakeApi = api ?? FakeCortexApi();
    final channel = _ShareChannel()..install();
    tester.view.physicalSize = const Size(420, 880);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      ProviderScope(
        key: UniqueKey(),
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(store ?? MemoryPairingStore(_pairing)),
          cortexApiProvider.overrideWithValue(fakeApi),
          connectionTesterProvider.overrideWithValue((url, token) async => _healthy),
        ],
        child: const CortexApp(),
      ),
    );
    await pumpFrames(tester, frames: 8);
    return _Demo(tester, fakeApi, channel);
  }

  /// Simulate the share sheet: Android holds a payload, the app resumes.
  Future<void> deliver(Map<Object?, Object?> payload) async {
    channel.pending = payload;
    // A real resume follows a pause; the scheduler ignores a repeated state.
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpFrames(tester, frames: 12);
  }
}

void main() {
  setUpAll(serveTestAssets);

  testWidgets('AC-2 — the app reads the pending share over cortex/share takeSharedContent',
      (tester) async {
    final demo = await _Demo.pump(tester);

    await demo.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': _sharedUrl,
    });

    // The channel method the app asks Android for, and the {mimeType, text}
    // answer it hands back, are what reaches the composer.
    expect(demo.channel.methods, contains('takeSharedContent'));
    expect(demo.channel.methods.last, 'takeSharedContent');
    expect(composerText(tester), _sharedUrl);
  });

  testWidgets('AC-3 — a text/plain share fills the composer verbatim and selects Chat',
      (tester) async {
    final demo = await _Demo.pump(tester);
    // The share lands while another tab is open: it must bring the user back.
    await tester.tap(find.text('Goals'));
    await pumpFrames(tester, frames: 6);
    expect(selectedTab(tester), 'Goals');

    await demo.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': _sharedUrl,
    });

    expect(selectedTab(tester), 'Chat');
    final field = tester.widget<TextField>(composerField());
    expect(field.controller!.text, _sharedUrl);
    expect(
      field.controller!.selection,
      TextSelection.collapsed(offset: _sharedUrl.length),
    );
    expect(sendEnabled(tester), isTrue);
    // The keyboard stays closed: prefill does not take focus.
    expect(tester.testTextInput.isVisible, isFalse);
  });

  testWidgets('AC-4 — the share sends nothing', (tester) async {
    final demo = await _Demo.pump(tester);

    await demo.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': _sharedUrl,
    });

    expect(composerText(tester), _sharedUrl);
    expect(demo.api.sentMessages, isEmpty);
    expect(demo.api.sentSessions, isEmpty);
    // The conversation itself is unchanged: still the empty state.
    expect(find.text('Nothing has happened yet'), findsOneWidget);
  });

  testWidgets('AC-5 — a non-text or blank share leaves the composer untouched',
      (tester) async {
    final demo = await _Demo.pump(tester);

    await demo.deliver(<Object?, Object?>{
      'mimeType': 'image/png',
      'text': _sharedUrl,
    });
    expect(composerText(tester), isEmpty);
    expect(sendEnabled(tester), isFalse);

    await demo.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': '   ',
    });
    expect(composerText(tester), isEmpty);
    expect(sendEnabled(tester), isFalse);

    // The shares were actually read and refused: the app consulted the channel.
    expect(demo.channel.methods, contains('takeSharedContent'));
  });

  testWidgets('AC-6 — a share during a streaming turn fills the field and disables Send',
      (tester) async {
    final demo = await _Demo.pump(tester);
    await tester.enterText(composerField(), 'start the turn');
    await tester.pump();
    await tester.tap(find.byTooltip('Send message'));
    await pumpFrames(tester, frames: 4);
    expect(demo.api.sentMessages, <String>['start the turn']);

    await demo.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': _sharedUrl,
    });

    expect(composerText(tester), _sharedUrl);
    expect(sendEnabled(tester), isFalse);
    expect(demo.api.sentMessages, <String>['start the turn']);

    await demo.api.endStream();
    await pumpFrames(tester, frames: 6);
    expect(sendEnabled(tester), isTrue);
  });

  testWidgets('AC-7 — a share into an ended or idle session prefills an empty conversation',
      (tester) async {
    for (final sessionState in <String>['ended', 'idle']) {
      final api = FakeCortexApi(
        session: Session(id: 'session-1', state: sessionState),
      );
      final demo = await _Demo.pump(tester, api: api);

      // Build a conversation in that state.
      await tester.enterText(composerField(), 'first message');
      await tester.pump();
      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 4);
      api.emit(
        const TurnDoneEvent(
          finalMessage: 'done',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      await pumpFrames(tester, frames: 4);
      final bar = sessionState == 'ended'
          ? 'This session has ended.'
          : 'This session is idle.';
      expect(find.text(bar), findsOneWidget);

      await demo.deliver(<Object?, Object?>{
        'mimeType': 'text/plain',
        'text': _sharedUrl,
      });

      // The old conversation cleared on screen; the composer is back.
      expect(find.text(bar), findsNothing);
      expect(find.text('first message'), findsNothing);
      expect(find.text('Nothing has happened yet'), findsOneWidget);
      expect(composerText(tester), _sharedUrl);
    }
  });

  testWidgets('AC-8 — a second share replaces the composer draft', (tester) async {
    final demo = await _Demo.pump(tester);
    await tester.enterText(composerField(), 'my draft');
    await tester.pump();
    expect(composerText(tester), 'my draft');

    await demo.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': _sharedUrl,
    });
    expect(composerText(tester), _sharedUrl);

    const String second = 'https://example.com/second?x=1#y';
    await demo.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': second,
    });
    expect(composerText(tester), second);
    expect(find.byType(Dialog), findsNothing);
    expect(find.byType(AlertDialog), findsNothing);
  });

  testWidgets('AC-9 — unpaired the share waits with the pairing notice and prefills after pairing',
      (tester) async {
    const String notice =
        'The text you shared is waiting. Pair Cortex and it lands in your composer.';
    final demo = await _Demo.pump(tester, store: MemoryPairingStore());
    expect(find.byType(PairingScreen), findsOneWidget);

    await demo.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': _sharedUrl,
    });
    expect(find.text(notice), findsOneWidget);

    await tester.enterText(
      find.widgetWithText(TextField, 'Base URL'),
      'http://10.0.2.2:8000',
    );
    await tester.enterText(find.widgetWithText(TextField, 'Token'), 'ctx_abc');
    await tester.tap(find.text('Pair'));
    await pumpFrames(tester, frames: 10);

    expect(find.byType(HomeShell), findsOneWidget);
    expect(composerText(tester), _sharedUrl);
  });
}
