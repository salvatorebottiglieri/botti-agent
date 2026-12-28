/// The Status screen's Notifications section: the OS permission state and
/// this device's push subscription, plus the one action each state offers.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../design/components.dart';
import '../../design/theme.dart';
import '../../design/tokens.dart';
import '../platform/notifications.dart';
import '../state/notification_center.dart';

/// Permission and push subscription, between the pairing card and Components.
class NotificationsSection extends ConsumerWidget {
  const NotificationsSection({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = context.cortex;
    final permission = ref.watch(notificationPermissionProvider).value ??
        NotificationPermissionState.notRequested;
    final push = ref.watch(
      notificationCenterProvider.select(
        (NotificationCenterState state) => (state.registered, state.subscriptionId),
      ),
    );

    final Widget? permissionAction = switch (permission) {
      NotificationPermissionState.granted => null,
      NotificationPermissionState.denied => OutlinedButton(
          onPressed: () => unawaited(ref.read(notificationGatewayProvider).openSystemSettings()),
          child: const Text('Open system settings'),
        ),
      NotificationPermissionState.notRequested => OutlinedButton(
          onPressed: () => unawaited(_requestPermission(ref)),
          child: const Text('Turn on notifications'),
        ),
    };

    return CortexCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _NotificationRow(
            color: permission == NotificationPermissionState.granted ? colors.success : colors.danger,
            name: permission == NotificationPermissionState.granted
                ? 'Notifications on'
                : 'Notifications off',
            nameColor: permission == NotificationPermissionState.granted
                ? colors.success
                : colors.danger,
            meta: switch (permission) {
              NotificationPermissionState.granted => 'Goals ending and consent requests alert you.',
              NotificationPermissionState.denied =>
                'Android blocked them for Cortex. Goals and consent requests will not alert you.',
              NotificationPermissionState.notRequested =>
                'Not asked yet. Goals ending and consent requests will not alert you.',
            },
          ),
          const SizedBox(height: CortexSpace.md),
          _NotificationRow(
            color: push.$1 ? colors.success : colors.neutral,
            name: 'Push subscription',
            meta: push.$1 ? 'Registered · this device' : 'Not registered',
          ),
          const SizedBox(height: CortexSpace.md),
          _NotificationRow(
            color: colors.neutral,
            name: 'Background traffic',
            meta: 'None: the server pushes, the app polls nothing.',
          ),
          if (permissionAction != null) ...[
            const SizedBox(height: CortexSpace.md),
            Align(alignment: Alignment.centerLeft, child: permissionAction),
          ],
        ],
      ),
    );
  }

  Future<void> _requestPermission(WidgetRef ref) async {
    await ref.read(notificationGatewayProvider).requestPermission();
    ref.invalidate(notificationPermissionProvider);
  }
}

/// One row: a state dot, a name, a sentence of explanation.
class _NotificationRow extends StatelessWidget {
  const _NotificationRow({
    required this.color,
    required this.name,
    required this.meta,
    this.nameColor,
  });

  final Color color;
  final String name;
  final String meta;
  final Color? nameColor;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: CortexSpace.xs),
          child: Container(
            width: CortexSize.dot,
            height: CortexSize.dot,
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
        ),
        const SizedBox(width: CortexSpace.sm),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(name, style: context.cortexText.labelLarge?.copyWith(color: nameColor)),
              const SizedBox(height: CortexSpace.xxs),
              Text(meta, style: context.cortexText.bodySmall),
            ],
          ),
        ),
      ],
    );
  }
}
