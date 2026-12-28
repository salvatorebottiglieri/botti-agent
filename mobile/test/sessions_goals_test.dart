/// Sessions and goals against a fake API: list, open, end, resume, create and
/// the live step progress of a running goal.
library;

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/state/history_cache.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:cortex_mobile/src/ui/goals_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

Future<FakeCortexApi> pumpApp(
  WidgetTester tester,
  FakeCortexApi api, {
  HistoryCache? historyCache,
}) async {
  tester.view.physicalSize = const Size(420, 900);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);

  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
        pushSubscriptionStoreProvider.overrideWithValue(
          MemoryPushSubscriptionStore(rationaleShown: true),
        ),
        cortexApiProvider.overrideWithValue(api),
        historyCacheProvider.overrideWithValue(historyCache ?? MemoryHistoryCache()),
      ],
      child: const CortexApp(),
    ),
  );
  await pumpFrames(tester);
  return api;
}

void main() {
  setUpAll(serveTestAssets);

  group('sessions', () {
    testWidgets('the list shows last activity and opens a session into chat',
        (tester) async {
      final now = DateTime.now();
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        sessions: <Session>[
          Session(id: 'session-1', state: 'active', lastActivityAt: now.subtract(const Duration(minutes: 4))),
          Session(id: 'session-2', state: 'idle', lastActivityAt: now.subtract(const Duration(hours: 2))),
        ],
      );
      await pumpApp(tester, api);

      await tester.tap(find.text('Sessions'));
      await pumpFrames(tester);

      expect(find.text('4 min ago'), findsOneWidget);
      expect(find.text('2 h ago'), findsOneWidget);

      await tester.tap(find.text('4 min ago'));
      await pumpFrames(tester, frames: 6);
      expect(find.byType(ChatScreen), findsOneWidget);
      expect(find.text('An empty session'), findsOneWidget);
    });

    testWidgets('an idle session resumes and an active one ends, in place', (tester) async {
      final now = DateTime.now();
      final api = FakeCortexApi(
        sessions: <Session>[
          Session(id: 'session-1', state: 'active', lastActivityAt: now),
          Session(id: 'session-2', state: 'idle', lastActivityAt: now),
        ],
      );
      await pumpApp(tester, api);
      await tester.tap(find.text('Sessions'));
      await pumpFrames(tester);

      // The idle session offers Resume; the active one offers End.
      expect(find.text('Resume'), findsOneWidget);
      expect(find.text('End'), findsNWidgets(2));

      await tester.tap(find.text('Resume'));
      await pumpFrames(tester);
      expect(find.text('Resume'), findsNothing);
      expect(api.session.state, 'active');

      await tester.tap(find.text('End').first);
      await pumpFrames(tester);
      expect(find.text('End'), findsOneWidget);
    });

    testWidgets('an empty list carries the voice and a way out', (tester) async {
      await pumpApp(tester, FakeCortexApi());
      await tester.tap(find.text('Sessions'));
      await pumpFrames(tester);

      expect(find.text('No sessions yet'), findsOneWidget);
      await tester.tap(find.text('Start one in chat'));
      await pumpFrames(tester);
      expect(find.byType(ChatScreen), findsOneWidget);
    });

    testWidgets('cached sessions show under the saved banner when offline', (tester) async {
      final now = DateTime.now();
      final cache = MemoryHistoryCache(
        CachedHistory(
          baseUrl: _pairing.baseUrl,
          cachedAt: DateTime(2026, 12, 28, 14, 2),
          sessions: <Session>[
            Session(
              id: 'session-cached',
              state: 'active',
              lastActivityAt: now.subtract(const Duration(minutes: 4)),
            ),
          ],
          turns: const <String, List<CachedTurn>>{},
        ),
      );
      final api = FakeCortexApi()
        ..listSessionsError = const CortexApiException(message: 'connection refused');
      await pumpApp(tester, api, historyCache: cache);
      await tester.tap(find.text('Sessions'));
      await pumpFrames(tester, frames: 6);

      expect(find.textContaining('Saved state'), findsOneWidget);
      expect(find.textContaining('last synced 14:02'), findsOneWidget);
      expect(find.text('4 min ago'), findsOneWidget);
      expect(find.text('active'), findsOneWidget);
    });
  });

  group('goals', () {
    testWidgets('the list shows status and steps; a new goal can be created', (tester) async {
      final api = FakeCortexApi(
        goals: <Goal>[
          const Goal(
            id: 'goal-1',
            description: 'Tidy the notes',
            status: 'running',
            priority: 'normal',
            steps: <GoalStep>[
              GoalStep(stepNumber: 1, action: 'grep for TODO', result: '3 hits'),
            ],
          ),
        ],
      );
      await pumpApp(tester, api);
      await tester.tap(find.text('Goals'));
      await pumpFrames(tester);

      expect(find.text('Tidy the notes'), findsOneWidget);
      expect(find.text('running'), findsOneWidget);
      expect(find.text('1 steps'), findsOneWidget);

      await tester.tap(find.text('New goal'));
      // The sheet slides up over a quarter of a second; tap it once it is in.
      await pumpTransition(tester);
      await tester.enterText(find.byType(TextField).last, 'Summarise the week');
      await tester.pump();
      await tester.ensureVisible(find.text('Start it'));
      await tester.pump();
      await tester.tap(find.text('Start it'));
      await pumpTransition(tester);

      expect(api.goals.first.description, 'Summarise the week');
      expect(find.text('Summarise the week'), findsOneWidget);
      expect(find.text('Start it'), findsNothing);
    });

    testWidgets('a goal runs: the open screen polls its steps and stops at the end',
        (tester) async {
      final api = FakeCortexApi(
        goals: <Goal>[
          const Goal(
            id: 'goal-1',
            description: 'Tidy the notes',
            status: 'running',
            priority: 'normal',
            steps: <GoalStep>[
              GoalStep(stepNumber: 1, action: 'grep for TODO', result: '3 hits'),
            ],
          ),
        ],
      );
      await pumpApp(tester, api);
      await tester.tap(find.text('Goals'));
      await pumpFrames(tester);

      await tester.tap(find.text('Tidy the notes'));
      await pumpFrames(tester, frames: 6);

      expect(find.byType(GoalDetailScreen), findsOneWidget);
      expect(find.text('1. grep for TODO'), findsOneWidget);
      expect(find.text('watching…'), findsOneWidget);

      // The agent takes another step: a poll picks it up.
      api.goals = <Goal>[
        const Goal(
          id: 'goal-1',
          description: 'Tidy the notes',
          status: 'running',
          priority: 'normal',
          steps: <GoalStep>[
            GoalStep(stepNumber: 1, action: 'grep for TODO', result: '3 hits'),
            GoalStep(stepNumber: 2, action: 'file_write notes.md'),
          ],
        ),
      ];
      await tester.pump(const Duration(seconds: 2));
      await pumpFrames(tester);
      expect(find.text('2. file_write notes.md'), findsOneWidget);

      // The goal ends: the poll loop stops and the result replaces the spinner.
      api.goals = <Goal>[
        const Goal(
          id: 'goal-1',
          description: 'Tidy the notes',
          status: 'completed',
          priority: 'normal',
          steps: <GoalStep>[
            GoalStep(stepNumber: 1, action: 'grep for TODO', result: '3 hits'),
            GoalStep(stepNumber: 2, action: 'file_write notes.md'),
          ],
          resultMessage: 'All tidy',
        ),
      ];
      await tester.pump(const Duration(seconds: 2));
      await pumpFrames(tester);
      expect(find.text('completed'), findsOneWidget);
      expect(find.text('All tidy'), findsOneWidget);
      expect(find.text('watching…'), findsNothing);

      // Predictive back and the app bar both come down to a pop; the test pops
      // the route directly so it does not depend on the button's position.
      tester.state<NavigatorState>(find.byType(Navigator).first).pop();
      await pumpTransition(tester);
      expect(find.byType(GoalDetailScreen), findsNothing);
    });

    testWidgets('an empty goal list says what a goal is', (tester) async {
      await pumpApp(tester, FakeCortexApi());
      await tester.tap(find.text('Goals'));
      await pumpFrames(tester);
      expect(find.text('No goals running'), findsOneWidget);
    });
  });
}
