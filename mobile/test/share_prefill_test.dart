/// The share into the composer: prefill, never send, ended/idle, streaming,
/// replacement and the unpaired wait, at the `CortexApp` seam.
library;

import 'package:cortex_mobile/design/components.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/state/share.dart';
import 'package:cortex_mobile/src/state/tabs.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/home_shell.dart';
import 'package:cortex_mobile/src/ui/pairing_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';
import 'support/share_harness.dart';

/// The app over a fake share platform, which delivers through the resume.
Future<ShareHarness> _pumpShare(
  WidgetTester tester, {
  PairingStore? store,
  FakeCortexApi? api,
  FakeSharePlatform? share,
}) {
  final fakeShare = share ?? FakeSharePlatform();
  return ShareHarness.pump(
    tester,
    store: store,
    api: api,
    overrides: <Override>[sharePlatformProvider.overrideWithValue(fakeShare)],
    stage: (payload) => fakeShare.payload = payload,
  );
}

void main() {
  setUpAll(serveTestAssets);

  testWidgets('a share fills the composer with the text and selects Chat', (tester) async {
    final harness = await _pumpShare(tester);
    // The share lands while another tab is open: it must bring the user back.
    await tester.tap(find.text('Goals'));
    await pumpFrames(tester, frames: 6);
    expect(
      tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
      HomeTab.goals.index,
    );

    await harness.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': sharedUrl,
    });

    expect(
      tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
      HomeTab.chat.index,
    );
    final field = tester.widget<TextField>(composerField());
    expect(field.controller!.text, sharedUrl);
    expect(
      field.controller!.selection,
      TextSelection.collapsed(offset: sharedUrl.length),
    );
    expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNotNull);
    // The keyboard stays closed: prefill does not take focus.
    expect(tester.testTextInput.isVisible, isFalse);
  });

  testWidgets('a share fills the composer and sends nothing', (tester) async {
    final harness = await _pumpShare(tester);

    await harness.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': sharedUrl,
    });

    final field = tester.widget<TextField>(composerField());
    expect(field.controller!.text, sharedUrl);
    expect(harness.api.sentMessages, isEmpty);
    expect(harness.api.sentSessions, isEmpty);
    expect(harness.api.createSessionCalls, 0);
    // The conversation itself is unchanged: still the empty state.
    expect(find.text('Nothing has happened yet'), findsOneWidget);
  });

  testWidgets('a non-text share leaves the composer untouched', (tester) async {
    final harness = await _pumpShare(tester);

    await harness.deliver(<Object?, Object?>{
      'mimeType': 'image/png',
      'text': sharedUrl,
    });
    expect(tester.widget<TextField>(composerField()).controller!.text, isEmpty);
    expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNull);

    await harness.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': '   ',
    });
    expect(tester.widget<TextField>(composerField()).controller!.text, isEmpty);
    expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNull);
  });

  testWidgets('a share during a streaming turn fills the field and disables Send',
      (tester) async {
    final harness = await _pumpShare(tester);
    await tester.enterText(composerField(), 'start the turn');
    await tester.pump();
    await tester.tap(find.byTooltip('Send message'));
    await pumpFrames(tester, frames: 4);
    expect(harness.api.sentMessages, <String>['start the turn']);

    await harness.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': sharedUrl,
    });

    expect(tester.widget<TextField>(composerField()).controller!.text, sharedUrl);
    expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNull);
    expect(harness.api.sentMessages, <String>['start the turn']);

    await harness.api.endStream();
    await pumpFrames(tester, frames: 6);
    expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNotNull);
  });

  testWidgets('a share into an ended or idle session prefills an empty conversation',
      (tester) async {
    for (final sessionState in <String>['ended', 'idle']) {
      final api = FakeCortexApi(
        session: Session(id: 'session-1', state: sessionState),
      );
      final harness = await _pumpShare(tester, api: api);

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
      expect(
        find.text(
          sessionState == 'ended'
              ? 'This session has ended.'
              : 'This session is idle.',
        ),
        findsOneWidget,
      );

      final created = api.createSessionCalls;
      final ended = api.endSessionCalls;
      final resumed = api.resumeSessionCalls;

      await harness.deliver(<Object?, Object?>{
        'mimeType': 'text/plain',
        'text': sharedUrl,
      });

      // The old conversation cleared on screen; the composer is back.
      expect(find.text('Nothing has happened yet'), findsOneWidget);
      expect(find.text('first message'), findsNothing);
      expect(tester.widget<TextField>(composerField()).controller!.text, sharedUrl);
      expect(api.createSessionCalls, created);
      expect(api.endSessionCalls, ended);
      expect(api.resumeSessionCalls, resumed);
    }
  });

  testWidgets('a second share replaces the composer draft', (tester) async {
    final harness = await _pumpShare(tester);
    await tester.enterText(composerField(), 'my draft');
    await tester.pump();

    await harness.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': sharedUrl,
    });
    expect(
      tester.widget<TextField>(composerField()).controller!.text,
      sharedUrl,
    );

    const second = 'https://example.com/second?x=1#y';
    await harness.deliver(<Object?, Object?>{
      'mimeType': 'text/plain',
      'text': second,
    });
    expect(tester.widget<TextField>(composerField()).controller!.text, second);
    expect(find.byType(Dialog), findsNothing);
    expect(find.byType(AlertDialog), findsNothing);
  });

  testWidgets('unpaired a share waits on the pairing screen and prefills after pairing',
      (tester) async {
    const notice =
        'The text you shared is waiting. Pair Cortex and it lands in your composer.';
    final share = FakeSharePlatform(payload: <Object?, Object?>{
      'mimeType': 'text/plain',
      'text': sharedUrl,
    });
    final harness = await _pumpShare(
      tester,
      store: MemoryPairingStore(),
      share: share,
    );

    expect(find.byType(PairingScreen), findsOneWidget);
    expect(find.text(notice), findsOneWidget);
    expect(tester.widget<CortexBanner>(find.byType(CortexBanner)).tone, BannerTone.info);

    // The pairing screen only watches: the share is still pending.
    await pumpFrames(tester, frames: 6);
    expect(find.text(notice), findsOneWidget);

    await tester.enterText(
      find.widgetWithText(TextField, 'Base URL'),
      'http://10.0.2.2:8000',
    );
    await tester.enterText(find.widgetWithText(TextField, 'Token'), 'ctx_abc');
    await tester.tap(find.text('Pair'));
    await pumpFrames(tester, frames: 10);

    expect(find.byType(HomeShell), findsOneWidget);
    expect(find.text(notice), findsNothing);
    expect(harness.api.createSessionCalls, 0);
    expect(
      tester.widget<TextField>(composerField()).controller!.text,
      sharedUrl,
    );
  });
}
