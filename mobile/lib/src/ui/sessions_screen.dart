/// The session list: what happened recently, and the two lifecycle actions that
/// keep a session usable from here.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/cortex_api.dart';
import '../api/models.dart';
import '../../design/components.dart';
import '../../design/mascot.dart';
import '../../design/theme.dart';
import '../../design/tokens.dart';
import '../state/chat_controller.dart';
import '../state/providers.dart';
import '../state/tabs.dart';
import 'format.dart';

/// Active sessions, newest first, with open/end/resume.
class SessionsScreen extends ConsumerWidget {
  const SessionsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final sessions = ref.watch(sessionsProvider);
    final cachedAt = sessions.value?.cachedAt;

    return Scaffold(
      appBar: AppBar(
        title: const Text('Sessions'),
        actions: [
          IconButton(
            tooltip: 'Refresh sessions',
            icon: const Icon(Icons.refresh),
            onPressed: () => ref.read(sessionsProvider.notifier).refresh(),
          ),
        ],
      ),
      body: SafeArea(
        child: Column(
          children: [
            if (sessions.value?.stale ?? false)
              CortexBanner(
                message: cachedAt == null
                    ? 'Saved state. Cortex is unreachable.'
                    : 'Saved state · last synced ${formatClock(cachedAt)}. '
                          'Cortex is unreachable.',
                tone: BannerTone.warning,
                actionLabel: 'Retry',
                onAction: () => ref.read(sessionsProvider.notifier).refresh(),
              ),
            Expanded(child: _body(context, ref, sessions)),
          ],
        ),
      ),
    );
  }

  Widget _body(BuildContext context, WidgetRef ref, AsyncValue<SessionsView> sessions) {
    if (sessions.isLoading && !sessions.hasValue) {
      return const Center(child: CircularProgressIndicator());
    }
    if (sessions.hasError && !sessions.hasValue) {
      final error = sessions.error;
      return CortexEmptyState(
        mascotState: MascotState.error,
        title: 'The session list did not load',
        body: error is CortexApiException ? error.message : '$error',
        actionLabel: 'Try again',
        onAction: () => ref.read(sessionsProvider.notifier).refresh(),
      );
    }
    final rows = sessions.value?.sessions ?? const <Session>[];
    if (rows.isEmpty) {
      return CortexEmptyState(
        mascotState: MascotState.idle,
        title: 'No sessions yet',
        body: 'A session starts the moment you send a message. They appear here with '
            'their last activity.',
        actionLabel: 'Start one in chat',
        onAction: () => ref.read(tabProvider.notifier).select(HomeTab.chat),
      );
    }
    return RefreshIndicator(
      onRefresh: () => ref.read(sessionsProvider.notifier).refresh(),
      child: ListView.separated(
        padding: const EdgeInsets.symmetric(
          horizontal: CortexSpace.pageGutter,
          vertical: CortexSpace.md,
        ),
        itemCount: rows.length,
        separatorBuilder: (_, _) => const SizedBox(height: CortexSpace.sm),
        itemBuilder: (context, index) => SessionTile(session: rows[index]),
      ),
    );
  }
}

/// One session row. Tapping opens it; the menu ends or resumes it in place.
class SessionTile extends ConsumerWidget {
  const SessionTile({required this.session, super.key});

  final Session session;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = context.cortex;
    final stateColor = switch (session.state) {
      'active' => colors.success,
      'idle' => colors.warning,
      'ended' => colors.neutral,
      _ => colors.neutral,
    };

    return Semantics(
      button: true,
      label: 'Session ${session.id}, ${session.state}, last activity '
          '${formatRelative(session.activity)}',
      child: CortexCard(
        padding: const EdgeInsets.symmetric(
          horizontal: CortexSpace.lg,
          vertical: CortexSpace.md,
        ),
        child: Row(
          children: [
            Expanded(
              child: InkWell(
                onTap: () {
                  ref.read(chatProvider.notifier).openSession(session.id);
                  ref.read(tabProvider.notifier).select(HomeTab.chat);
                },
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    StatusDot(color: stateColor, label: session.state),
                    const SizedBox(height: CortexSpace.xs),
                    Text(
                      formatRelative(session.activity),
                      style: context.cortexText.bodySmall,
                    ),
                  ],
                ),
              ),
            ),
            if (session.canResume)
              TextButton(
                onPressed: () => ref.read(sessionsProvider.notifier).resume(session.id),
                child: const Text('Resume'),
              ),
            if (!session.isEnded)
              TextButton(
                onPressed: () => ref.read(sessionsProvider.notifier).end(session.id),
                child: const Text('End'),
              ),
          ],
        ),
      ),
    );
  }
}
