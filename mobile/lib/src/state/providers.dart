/// The providers: store, API, haptics, pairing, health, sessions and goals.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/cortex_api.dart';
import '../api/models.dart';
import '../platform/haptics.dart';
import '../platform/launch_source.dart';
import '../platform/voice.dart';
import '../platform/widget_bridge.dart';
import '../storage/pairing_store.dart';
import '../storage/theme_store.dart';
import 'health_history.dart';
import 'history_cache.dart';
import 'notification_center.dart';

/// Overridden at bootstrap with a [DevicePairingStore] when device storage is
/// available, and with an in-memory store in tests.
final Provider<PairingStore> pairingStoreProvider = Provider<PairingStore>(
  (ref) => DevicePairingStore(),
);

/// The persisted theme choice: overridden at bootstrap with a
/// [DeviceThemeStore] when device storage is available, and the in-memory
/// fallback in tests and when storage is unavailable.
final Provider<ThemeStore> themeStoreProvider = Provider<ThemeStore>(
  (ref) => MemoryThemeStore(),
);

/// The device-side history cache. Overridden at bootstrap with the
/// device-backed cache and in tests with an in-memory fake.
final Provider<HistoryCache> historyCacheProvider = Provider<HistoryCache>(
  (ref) => deviceHistoryCache(),
);

/// The paired server and token, or null when unpaired.
final AsyncNotifierProvider<PairingController, Pairing?> pairingProvider =
    AsyncNotifierProvider<PairingController, Pairing?>(PairingController.new);

/// The client, built from the pairing. Overridden with a fake in widget tests.
final Provider<CortexApi> cortexApiProvider = Provider<CortexApi>((ref) {
  final pairing = ref.watch(pairingProvider).value;
  if (pairing == null) {
    throw StateError('No Cortex is paired.');
  }
  final api = HttpCortexApi(baseUrl: pairing.baseUrl, token: pairing.token);
  ref.onDispose(api.close);
  return api;
});

/// Tests a candidate pairing against `GET /health` before it is saved.
typedef ConnectionTester = Future<Health> Function(String baseUrl, String token);

/// The real tester: a throwaway client, so a failed test cannot leave a broken
/// pairing behind. Overridden in widget tests.
final Provider<ConnectionTester> connectionTesterProvider = Provider<ConnectionTester>((ref) {
  return (String baseUrl, String token) async {
    final api = HttpCortexApi(baseUrl: baseUrl, token: token);
    try {
      return await api.health();
    } finally {
      api.close();
    }
  };
});

/// Haptics, gated on the system setting.
final Provider<Haptics> hapticsProvider = Provider<Haptics>((ref) => Haptics());

/// Speech recognition over the Android bridge; overridden with a fake in tests.
final Provider<VoiceRecognizer> voiceRecognizerProvider =
    Provider<VoiceRecognizer>((ref) {
  final recognizer = PlatformVoiceRecognizer();
  ref.onDispose(recognizer.dispose);
  return recognizer;
});

/// Text-to-speech over the Android bridge; overridden with a fake in tests.
final Provider<Speaker> speakerProvider = Provider<Speaker>((ref) {
  final speaker = PlatformSpeaker();
  ref.onDispose(speaker.dispose);
  return speaker;
});

/// The launcher shortcut source; overridden with a fake in tests.
final Provider<LaunchSource> launchSourceProvider = Provider<LaunchSource>(
  (ref) => const SystemLaunchSource(),
);

/// The home-widget bridge; overridden with a fake in tests.
final Provider<WidgetBridge> widgetBridgeProvider = Provider<WidgetBridge>(
  (ref) => const SystemWidgetBridge(),
);

/// The reads and writes of the pairing.
class PairingController extends AsyncNotifier<Pairing?> {
  PairingStore get _store => ref.read(pairingStoreProvider);

  @override
  Future<Pairing?> build() => _store.load();

  /// Persist a pair. The caller has already tested the connection.
  ///
  /// After the pair is saved, best-effort register this device's UnifiedPush
  /// endpoint: a missing distributor or a failed registration never blocks
  /// pairing (D6).
  Future<void> save(Pairing pairing) async {
    await _store.save(pairing);
    ref.read(healthHistoryProvider.notifier).clear();
    state = AsyncData<Pairing?>(pairing);
    ref.invalidate(cortexApiProvider);
    ref.invalidate(sessionsProvider);
    try {
      await ref.read(notificationCenterProvider.notifier).registerDevice();
    } catch (_) {
      // Notifications are hints: pairing succeeded regardless.
    }
  }

  /// Forget both halves, removing this device's push subscription first
  /// (best effort) and every saved session and message on the device.
  Future<void> unpair() async {
    try {
      await ref.read(notificationCenterProvider.notifier).unregisterDevice();
    } catch (_) {
      // A failed removal never blocks an Unpair.
    }
    await _store.clear();
    await ref.read(historyCacheProvider).clear();
    ref.read(healthHistoryProvider.notifier).clear();
    state = const AsyncData<Pairing?>(null);
    ref.invalidate(cortexApiProvider);
    ref.invalidate(sessionsProvider);
  }

  /// Re-read storage (on resume).
  Future<void> reload() async {
    state = AsyncData<Pairing?>(await _store.load());
  }
}

/// The bounded per-component health history, recorded beside the health fetch.
final NotifierProvider<HealthHistoryController, HealthHistory> healthHistoryProvider =
    NotifierProvider<HealthHistoryController, HealthHistory>(HealthHistoryController.new);

/// Records successful health answers and clears on pairing changes.
class HealthHistoryController extends Notifier<HealthHistory> {
  @override
  HealthHistory build() => const HealthHistory();

  void record(Health health, {DateTime? observedAt}) {
    state = state.record(health, observedAt: observedAt);
  }

  void clear() {
    state = state.clear();
  }
}

/// `GET /health`, refreshed on resume and on pull-to-refresh.
final AsyncNotifierProvider<HealthController, Health> healthProvider =
    AsyncNotifierProvider<HealthController, Health>(HealthController.new);

/// Fetches the per-component status surface.
class HealthController extends AsyncNotifier<Health> {
  @override
  Future<Health> build() async {
    final health = await ref.read(cortexApiProvider).health();
    if (ref.mounted) {
      ref.read(healthHistoryProvider.notifier).record(health);
    }
    return health;
  }

  Future<void> refresh() async {
    state = const AsyncValue<Health>.loading();
    final result = await AsyncValue.guard(() => ref.read(cortexApiProvider).health());
    if (result.hasValue) {
      ref.read(healthHistoryProvider.notifier).record(result.requireValue);
    }
    state = result;
  }
}

/// The sessions list as the screen reads it: server truth or saved state.
class SessionsView {
  const SessionsView({required this.sessions, this.stale = false, this.cachedAt});

  final List<Session> sessions;
  final bool stale;
  final DateTime? cachedAt;

  SessionsView copyWith({List<Session>? sessions, bool? stale, DateTime? cachedAt}) {
    return SessionsView(
      sessions: sessions ?? this.sessions,
      stale: stale ?? this.stale,
      cachedAt: cachedAt ?? this.cachedAt,
    );
  }
}

/// `GET /sessions`, newest first.
final AsyncNotifierProvider<SessionsController, SessionsView> sessionsProvider =
    AsyncNotifierProvider<SessionsController, SessionsView>(SessionsController.new);

/// The current pairing, or null while none is known.
Future<Pairing?> currentPairing(Ref ref) async {
  final value = ref.read(pairingProvider);
  if (value.hasValue) return value.value;
  try {
    return await ref.read(pairingProvider.future);
  } catch (_) {
    return null;
  }
}

/// The stored cache entry for [pairing], or null when absent, unreadable or
/// written for another pairing's baseUrl.
Future<CachedHistory?> loadCacheForPairing(Ref ref, Pairing pairing) async {
  try {
    final cached = await ref.read(historyCacheProvider).load();
    if (cached == null || cached.baseUrl != pairing.baseUrl) return null;
    return cached;
  } catch (_) {
    return null;
  }
}

/// The stored cache entry for the current pairing, or null.
Future<CachedHistory?> loadCachedHistory(Ref ref) async {
  final pairing = await currentPairing(ref);
  if (pairing == null) return null;
  return loadCacheForPairing(ref, pairing);
}

/// Save [history] best effort: unavailable storage never breaks the caller.
Future<void> saveCachedHistory(Ref ref, CachedHistory history) async {
  try {
    await ref.read(historyCacheProvider).save(history);
  } catch (_) {
    // Cache writes are best-effort: storage unavailable leaves no cache.
  }
}

/// Lists sessions and mutates their lifecycle, falling back to saved state.
class SessionsController extends AsyncNotifier<SessionsView> {
  @override
  Future<SessionsView> build() => _load();

  Future<void> refresh() async {
    state = const AsyncValue<SessionsView>.loading();
    state = await AsyncValue.guard(_load);
  }

  Future<void> end(String sessionId) async {
    final ended = await ref.read(cortexApiProvider).endSession(sessionId);
    _replace(ended);
  }

  Future<void> resume(String sessionId) async {
    final resumed = await ref.read(cortexApiProvider).resumeSession(sessionId);
    _replace(resumed);
  }

  Future<SessionsView> _load() async {
    try {
      final sessions = await ref.read(cortexApiProvider).listSessions();
      await _writeSessions(sessions);
      return SessionsView(sessions: sessions);
    } catch (error, stackTrace) {
      final cached = await loadCachedHistory(ref);
      if (cached != null) {
        return SessionsView(
          sessions: cached.sessions,
          stale: true,
          cachedAt: cached.cachedAt,
        );
      }
      Error.throwWithStackTrace(error, stackTrace);
    }
  }

  Future<void> _writeSessions(List<Session> sessions) async {
    final pairing = await currentPairing(ref);
    if (pairing == null) return;
    final existing = await loadCacheForPairing(ref, pairing);
    await saveCachedHistory(
      ref,
      CachedHistory(
        version: CortexCache.schemaVersion,
        baseUrl: pairing.baseUrl,
        cachedAt: DateTime.now().toUtc(),
        sessions: sessions,
        turns: existing?.turns ?? const <String, List<CachedTurn>>{},
      ),
    );
  }

  void _replace(Session updated) {
    final current = state.value;
    if (current == null) return;
    final sessions = <Session>[
      for (final session in current.sessions) session.id == updated.id ? updated : session,
    ];
    state = AsyncData<SessionsView>(current.copyWith(sessions: sessions));
    unawaited(_writeSessions(sessions));
  }
}

/// `GET /goals`, and `POST /goals` for creating one.
final AsyncNotifierProvider<GoalsController, List<Goal>> goalsProvider =
    AsyncNotifierProvider<GoalsController, List<Goal>>(GoalsController.new);

/// Lists goals and creates them.
class GoalsController extends AsyncNotifier<List<Goal>> {
  @override
  Future<List<Goal>> build() => ref.read(cortexApiProvider).listGoals();

  Future<void> refresh() async {
    state = const AsyncValue<List<Goal>>.loading();
    state = await AsyncValue.guard(() => ref.read(cortexApiProvider).listGoals());
  }

  /// Create a goal; the route starts it. Returns the created goal.
  Future<Goal> create({required String description, String priority = 'normal'}) async {
    final goal = await ref.read(cortexApiProvider).createGoal(
          description: description,
          priority: priority,
        );
    final current = state.value ?? const <Goal>[];
    state = AsyncData<List<Goal>>(<Goal>[goal, ...current]);
    return goal;
  }
}

/// `GET /admin/minions`, in the server's order.
final AsyncNotifierProvider<MinionsController, List<Minion>> minionsProvider =
    AsyncNotifierProvider<MinionsController, List<Minion>>(
      MinionsController.new,
      // Manual refresh only: Riverpod 3's default automatic retry would issue
      // GET /admin/minions again on its own after a failure.
      retry: (_, _) => null,
    );

/// Lists registered minions; manual refresh only, no polling.
class MinionsController extends AsyncNotifier<List<Minion>> {
  @override
  Future<List<Minion>> build() => ref.read(cortexApiProvider).listMinions();

  Future<void> refresh() async {
    state = const AsyncValue<List<Minion>>.loading();
    state = await AsyncValue.guard(() => ref.read(cortexApiProvider).listMinions());
  }
}

/// The state of one minion's detail screen.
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
}

/// `GET /admin/minions/{id}`, opened by the detail screen.
final NotifierProvider<MinionDetailController, MinionDetailState> minionDetailProvider =
    NotifierProvider<MinionDetailController, MinionDetailState>(MinionDetailController.new);

/// Loads one minion on open and refresh; no timer.
class MinionDetailController extends Notifier<MinionDetailState> {
  @override
  MinionDetailState build() => const MinionDetailState();

  /// Open a minion: a spinner replaces any previous content.
  Future<void> open(String minionId) async {
    if (!ref.mounted) return;
    state = const MinionDetailState(loading: true);
    await _load(minionId);
  }

  /// Refresh keeping the visible minion until the answer arrives.
  Future<void> refresh(String minionId) async {
    if (!ref.mounted) return;
    state = MinionDetailState(minion: state.minion, loading: true);
    await _load(minionId);
  }

  Future<void> _load(String minionId) async {
    try {
      final minion = await ref.read(cortexApiProvider).getMinion(minionId);
      if (!ref.mounted) return;
      state = MinionDetailState(minion: minion);
    } on CortexApiException catch (error) {
      if (!ref.mounted) return;
      if (error.isNotFound) {
        state = const MinionDetailState(notFound: true);
      } else {
        state = MinionDetailState(minion: state.minion, error: error.message);
      }
    } catch (error) {
      if (!ref.mounted) return;
      state = MinionDetailState(minion: state.minion, error: error.toString());
    }
  }
}

/// One goal, watched while its screen is open.
class GoalDetailState {
  const GoalDetailState({this.goal, this.loading = false, this.error});

  final Goal? goal;
  final bool loading;
  final String? error;

  bool get polling => goal?.isRunning ?? false;

  GoalDetailState copyWith({Goal? goal, bool? loading, String? error, bool clearError = false}) {
    return GoalDetailState(
      goal: goal ?? this.goal,
      loading: loading ?? this.loading,
      error: clearError ? null : (error ?? this.error),
    );
  }
}

/// Polls `GET /goals/{id}` while the goal is open and still running.
///
/// No websocket: the goals route is the whole contract, and a 2 s poll on a
/// screen someone is watching is cheaper than a new connection.
final NotifierProvider<GoalDetailController, GoalDetailState> goalDetailProvider =
    NotifierProvider<GoalDetailController, GoalDetailState>(GoalDetailController.new);

/// The poll loop for one goal.
class GoalDetailController extends Notifier<GoalDetailState> {
  Timer? _timer;

  /// Whether this screen has seen the goal running; the terminal notification
  /// fires on the transition, never when an already-terminal goal is reopened.
  bool _sawRunning = false;

  @override
  GoalDetailState build() {
    ref.onDispose(stop);
    return const GoalDetailState();
  }

  /// Open a goal and poll it while it runs.
  Future<void> open(String goalId) async {
    stop();
    _sawRunning = false;
    state = GoalDetailState(loading: true);
    await _load(goalId);
    _schedulePoll(goalId);
  }

  /// Fetch once, keeping the previous goal visible while the request is out.
  Future<void> refresh(String goalId) => _load(goalId);

  Future<void> _load(String goalId) async {
    try {
      final goal = await ref.read(cortexApiProvider).getGoal(goalId);
      if (!ref.mounted) return;
      final reachedTerminal = goal.isTerminal && _sawRunning;
      state = GoalDetailState(goal: goal, loading: false);
      if (!goal.isTerminal) {
        _sawRunning = true;
        return;
      }
      if (reachedTerminal) {
        // The transition only: the poll stops, and a refresh of the terminal
        // goal must not raise the same notification again.
        _sawRunning = false;
        ref.read(notificationCenterProvider.notifier).onGoalTerminal(goal);
      }
    } catch (e) {
      if (!ref.mounted) return;
      state = state.copyWith(loading: false, error: _describe(e));
    }
  }

  void _schedulePoll(String goalId) {
    _timer?.cancel();
    _timer = Timer.periodic(CortexGoalPoll.interval, (timer) async {
      final goal = state.goal;
      if (goal == null || goal.isTerminal) {
        timer.cancel();
        return;
      }
      await _load(goalId);
      if (state.goal?.isTerminal ?? false) timer.cancel();
    });
  }

  /// Stop polling: the screen closed, or the goal ended.
  void stop() {
    _timer?.cancel();
    _timer = null;
  }

  static String _describe(Object error) =>
      error is CortexApiException ? error.message : error.toString();
}

/// The poll cadence; here rather than in the widget, because a timer is
/// behaviour, not a token.
abstract final class CortexGoalPoll {
  static const Duration interval = Duration(seconds: 2);
}
