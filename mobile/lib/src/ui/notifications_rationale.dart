/// The one-time notification rationale: a bottom sheet over Chat shown once
/// after pairing, before the Android 13+ system dialog.
///
/// Only the primary button asks the OS for permission; either button records
/// the answer, so the sheet never appears again (D5, product review 2026-12-28).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../design/theme.dart';
import '../../design/tokens.dart';
import '../platform/notifications.dart';
import '../state/notification_center.dart';

/// The sheet's copy and the two actions.
class NotificationsRationaleSheet extends ConsumerWidget {
  const NotificationsRationaleSheet({super.key});

  /// The three reasons, in the order the mockup prints them.
  static const List<String> bullets = <String>[
    'When a goal you started finishes or fails.',
    'When a host call is waiting for your consent.',
    'When a turn ends while you are in another app.',
  ];

  static Future<void> show(BuildContext context) {
    return showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: context.cortex.surface,
      builder: (_) => const NotificationsRationaleSheet(),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = context.cortex;
    return SafeArea(
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(context).height * CortexSize.sheetMaxHeightFraction,
        ),
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(CortexSpace.pageGutter),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('Get told when Cortex needs you', style: context.cortexText.titleMedium),
              const SizedBox(height: CortexSpace.sm),
              Text(
                'Cortex runs on your own machine, so the phone has to be told when something '
                'happens while it is in your pocket.',
                style: context.cortexText.bodyMedium,
              ),
              const SizedBox(height: CortexSpace.md),
              for (final bullet in bullets)
                Padding(
                  padding: const EdgeInsets.only(bottom: CortexSpace.xs),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '•',
                        style: context.cortexText.bodyMedium?.copyWith(color: colors.accent),
                      ),
                      const SizedBox(width: CortexSpace.sm),
                      Expanded(
                        child: Text(bullet, style: context.cortexText.bodyMedium),
                      ),
                    ],
                  ),
                ),
              const SizedBox(height: CortexSpace.lg),
              Wrap(
                spacing: CortexSpace.sm,
                runSpacing: CortexSpace.sm,
                children: [
                  FilledButton(
                    onPressed: () => unawaited(_turnOn(context, ref)),
                    child: const Text('Turn on notifications'),
                  ),
                  TextButton(
                    onPressed: () => unawaited(_notNow(context, ref)),
                    child: const Text('Not now'),
                  ),
                ],
              ),
              const SizedBox(height: CortexSpace.md),
              Text(
                'No analytics, no background polling. Push travels through your own ntfy server, '
                'not Google.',
                style: context.cortexText.labelSmall,
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _turnOn(BuildContext context, WidgetRef ref) async {
    await ref.read(notificationGatewayProvider).requestPermission();
    await _remember(ref);
    ref.invalidate(notificationPermissionProvider);
    if (context.mounted) unawaited(Navigator.of(context).maybePop());
  }

  Future<void> _notNow(BuildContext context, WidgetRef ref) async {
    await _remember(ref);
    if (context.mounted) unawaited(Navigator.of(context).maybePop());
  }

  Future<void> _remember(WidgetRef ref) async {
    try {
      await ref.read(pushSubscriptionStoreProvider).saveRationaleShown();
    } catch (_) {
      // Storage unavailable: the sheet was answered; nothing else to record.
    }
  }
}
