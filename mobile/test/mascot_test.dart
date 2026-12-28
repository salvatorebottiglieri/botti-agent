/// The mascot's four states, its breath, and the haptic accent — including the
/// system setting that can switch it off.
library;

import 'package:cortex_mobile/design/mascot.dart';
import 'package:cortex_mobile/design/tokens.dart';
import 'package:cortex_mobile/src/platform/haptics.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/presence.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/ui/presence_mascot.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

/// A chat controller whose state the test sets.
class StubChatController extends ChatController {
  StubChatController(this._initial);

  final ChatState _initial;

  @override
  ChatState build() => _initial;

  void show(ChatState next) => state = next;
}

Widget wrap(Widget child, {List<Override> overrides = const <Override>[]}) {
  return ProviderScope(
    overrides: overrides,
    child: MaterialApp(
      theme: ThemeData.dark(),
      home: Scaffold(body: Center(child: child)),
    ),
  );
}

Finder mascotTransform() => find
    .descendant(of: find.byType(Mascot), matching: find.byType(Transform))
    .first;

Image imageOf(WidgetTester tester) {
  return tester.widget<Image>(find.byType(Image));
}

void main() {
  setUpAll(serveTestAssets);

  group('Mascot', () {
    testWidgets('pins the asset and the semantics label of all four states', (tester) async {
      final semantics = tester.ensureSemantics();
      for (final state in MascotState.values) {
        await tester.pumpWidget(wrap(Mascot(state: state)));
        await pumpFrames(tester);

        final image = imageOf(tester);
        expect(
          (image.image as AssetImage).assetName,
          state.asset,
          reason: 'asset for $state',
        );
        expect(find.bySemanticsLabel(state.semanticsLabel), findsOneWidget);
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
      }
      semantics.dispose();
    });

    testWidgets('the ring colour is the state signal', (tester) async {
      final semantics = tester.ensureSemantics();
      for (final state in MascotState.values) {
        await tester.pumpWidget(wrap(Mascot(state: state)));
        await pumpFrames(tester);
        final container = tester.widget<Container>(find.byType(Container).first);
        final decoration = container.decoration! as BoxDecoration;
        expect(decoration.border, isNotNull);
        final border = decoration.border! as Border;
        expect(border.top.color, state.ringColor(CortexColors.dark));
        await tester.pumpWidget(const SizedBox.shrink());
      }
      semantics.dispose();
    });

    testWidgets('idle breathes: the scale moves between frames', (tester) async {
      await tester.pumpWidget(wrap(const Mascot(state: MascotState.idle)));
      await pumpFrames(tester, frames: 1);
      final first = tester.widget<Transform>(mascotTransform()).transform.storage[0];
      await tester.pump(const Duration(milliseconds: 900));
      final second = tester.widget<Transform>(mascotTransform()).transform.storage[0];
      expect(second, isNot(closeTo(first, 0.0001)));
    });

    testWidgets('the error state holds still', (tester) async {
      await tester.pumpWidget(wrap(const Mascot(state: MascotState.error)));
      await pumpFrames(tester, frames: 1);
      final first = tester.widget<Transform>(mascotTransform()).transform.storage[0];
      await tester.pump(const Duration(milliseconds: 900));
      final second = tester.widget<Transform>(mascotTransform()).transform.storage[0];
      expect(second, closeTo(first, 0.0001));
    });

    testWidgets('reduced motion removes the breath entirely', (tester) async {
      await tester.pumpWidget(
        wrap(
          const MediaQuery(
            data: MediaQueryData(disableAnimations: true),
            child: Mascot(state: MascotState.thinking),
          ),
        ),
      );
      await pumpFrames(tester);
      expect(find.descendant(of: find.byType(Mascot), matching: find.byType(Transform)), findsNothing);
      expect(tester.takeException(), isNull);
    });
  });

  group('Haptics', () {
    test('the system setting is checked, cached, and respected', () async {
      final platform = FakeHapticsPlatform(enabled: false);
      final sink = RecordingHapticSink();
      final haptics = Haptics(platform: platform, sink: sink);

      await haptics.pulse(HapticPulse.light);
      expect(sink.calls, isEmpty);

      platform.enabled = true;
      await haptics.pulse(HapticPulse.light);
      // The false answer is still cached: nothing fires until the cache turns.
      expect(sink.calls, isEmpty);

      haptics.refresh();
      await haptics.pulse(HapticPulse.light);
      expect(sink.calls, <String>['light']);
    });

    test('a pulse maps to its own strength', () async {
      final sink = RecordingHapticSink();
      final haptics = Haptics(platform: FakeHapticsPlatform(), sink: sink);
      await haptics.pulse(HapticPulse.selection);
      await haptics.pulse(HapticPulse.medium);
      expect(sink.calls, <String>['selection', 'medium']);
    });
  });

  group('presence', () {
    test('the mascot state follows the turn', () {
      final idle = const ChatState();
      expect(presenceState(idle), MascotState.idle);

      final thinking = idle.copyWith(
        turns: const <Turn>[
          Turn(id: 't1', userMessage: 'hi'),
        ],
      );
      expect(presenceState(thinking), MascotState.thinking);

      final acting = idle.copyWith(
        turns: <Turn>[
          Turn(
            id: 't1',
            userMessage: 'hi',
            parts: <TurnPart>[
              ToolPart(
                id: 'tool-1',
                toolName: 'file_read',
                toolCallId: 'c1',
                startedAt: DateTime.now(),
              ),
            ],
          ),
        ],
      );
      expect(presenceState(acting), MascotState.acting);

      final failed = idle.copyWith(
        turns: const <Turn>[
          Turn(id: 't1', userMessage: 'hi', status: TurnStatus.failed),
        ],
      );
      expect(presenceState(failed), MascotState.error);
    });

    testWidgets('a state change is a haptic accent when the system allows it', (tester) async {
      final stub = StubChatController(const ChatState());
      final sink = RecordingHapticSink();
      final haptics = Haptics(platform: FakeHapticsPlatform(), sink: sink);

      await tester.pumpWidget(
        wrap(
          const PresenceMascot(),
          overrides: <Override>[
            chatProvider.overrideWith(() => stub),
            hapticsProvider.overrideWithValue(haptics),
          ],
        ),
      );
      await pumpFrames(tester);
      expect(find.bySemanticsLabel('Cortex is idle'), findsOneWidget);

      stub.show(
        const ChatState(
          turns: <Turn>[Turn(id: 't1', userMessage: 'hi')],
        ),
      );
      await pumpFrames(tester);

      expect(find.bySemanticsLabel('Cortex is thinking'), findsOneWidget);
      expect(sink.calls, <String>['light']);
    });

    testWidgets('and it is silent when the system setting is off', (tester) async {
      final stub = StubChatController(const ChatState());
      final sink = RecordingHapticSink();
      final haptics = Haptics(
        platform: FakeHapticsPlatform(enabled: false),
        sink: sink,
      );

      await tester.pumpWidget(
        wrap(
          const PresenceMascot(),
          overrides: <Override>[
            chatProvider.overrideWith(() => stub),
            hapticsProvider.overrideWithValue(haptics),
          ],
        ),
      );
      await pumpFrames(tester);

      stub.show(
        const ChatState(
          turns: <Turn>[Turn(id: 't1', userMessage: 'hi')],
        ),
      );
      await pumpFrames(tester);

      expect(find.bySemanticsLabel('Cortex is thinking'), findsOneWidget);
      expect(sink.calls, isEmpty);
    });
  });
}
