/// Presence: what the server says about itself, measured from the phone, and
/// the pairing controls.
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
import '../state/health_history.dart';
import '../state/providers.dart';
import '../state/tabs.dart';
import 'format.dart';
import 'minions_screen.dart';
import 'notifications_section.dart';

/// Health per component, with latency, refreshed on resume and on pull.
class StatusScreen extends ConsumerWidget {
  const StatusScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final health = ref.watch(healthProvider);
    final history = ref.watch(healthHistoryProvider);
    final pairing = ref.watch(pairingProvider).value;
    final mode = ref.watch(themeModeProvider);

    return Scaffold(
      appBar: AppBar(
        title: const Text('Status'),
        actions: [
          IconButton(
            tooltip: 'Refresh health',
            icon: const Icon(Icons.refresh),
            onPressed: () => ref.read(healthProvider.notifier).refresh(),
          ),
        ],
      ),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: () => ref.read(healthProvider.notifier).refresh(),
          child: ListView(
            padding: const EdgeInsets.all(CortexSpace.pageGutter),
            children: [
              _PairingCard(
                baseUrl: pairing?.baseUrl ?? 'unpaired',
                onUnpair: () => _confirmUnpair(context, ref),
              ),
              const SizedBox(height: CortexSpace.lg),
              const CortexSectionLabel('Notifications'),
              const SizedBox(height: CortexSpace.sm),
              const NotificationsSection(),
              const SizedBox(height: CortexSpace.lg),
              const CortexSectionLabel('Components'),
              const SizedBox(height: CortexSpace.sm),
              _health(context, ref, health, history),
              const SizedBox(height: CortexSpace.lg),
              const CortexSectionLabel('Minions'),
              const SizedBox(height: CortexSpace.sm),
              const _MinionsEntry(),
              const SizedBox(height: CortexSpace.lg),
              const CortexSectionLabel('Appearance'),
              const SizedBox(height: CortexSpace.sm),
              CortexCard(
                // A ListTile paints its ink on the nearest Material, and the
                // card's own background would hide it.
                child: Material(
                  color: Colors.transparent,
                  child: SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    value: mode == ThemeMode.light,
                    onChanged: (_) => ref.read(themeModeProvider.notifier).toggle(),
                    title: const Text('Light theme'),
                    subtitle: const Text('Dark is the default.'),
                  ),
                ),
              ),
              const SizedBox(height: CortexSpace.lg),
              Text(
                'No analytics and no background polling: push is inbound — your Cortex pushes to '
                'this phone through your own ntfy server, and the app polls nothing. /health on '
                'resume is the only call it makes on its own.',
                style: context.cortexText.bodySmall,
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _health(
    BuildContext context,
    WidgetRef ref,
    AsyncValue<Health> health,
    HealthHistory history,
  ) {
    if (health.isLoading && !health.hasValue) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: CortexSpace.xl),
        child: Center(
          child: Column(
            children: [
              const Mascot(state: MascotState.thinking, size: MascotSize.card),
              const SizedBox(height: CortexSpace.md),
              Text('Asking your Cortex how it is…', style: context.cortexText.bodyMedium),
            ],
          ),
        ),
      );
    }
    // Riverpod 3 keeps the previous value on an AsyncError, so a failed refresh
    // must still surface the error card even when older data is present.
    if (health.hasError) {
      final error = health.error;
      final message = error is CortexApiException ? error.message : '$error';
      return CortexCard(
        accent: context.cortex.danger,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Mascot(state: MascotState.error, size: MascotSize.inline),
                const SizedBox(width: CortexSpace.md),
                Expanded(
                  child: Text('Your Cortex did not answer', style: context.cortexText.labelLarge),
                ),
              ],
            ),
            const SizedBox(height: CortexSpace.sm),
            Text(message, style: context.cortexText.bodySmall),
            const SizedBox(height: CortexSpace.sm),
            OutlinedButton(
              onPressed: () => ref.read(healthProvider.notifier).refresh(),
              child: const Text('Try again'),
            ),
          ],
        ),
      );
    }
    final value = health.value;
    if (value == null) return const SizedBox.shrink();
    return Column(
      children: [
        for (final component in value.components.values)
          Padding(
            padding: const EdgeInsets.only(bottom: CortexSpace.sm),
            child: ComponentRow(
              component: component,
              roundTrip: value.roundTrip,
              trend: history.trendFor(component.name),
            ),
          ),
        if (value.components.isEmpty)
          Text('This server reports no components.', style: context.cortexText.bodySmall),
        const SizedBox(height: CortexSpace.sm),
        Text(
          'version ${value.version}'
          '${value.roundTrip == null ? '' : ' · answered in ${value.roundTrip!.inMilliseconds} ms'}',
          style: context.cortexText.labelSmall,
        ),
      ],
    );
  }

  Future<void> _confirmUnpair(BuildContext context, WidgetRef ref) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: context.cortex.surfaceRaised,
        title: const Text('Unpair this phone?'),
        content: const Text(
          'Unpairing removes the server address, the token and every saved '
          'session and message on this device.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('Keep it'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('Unpair'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    ref.read(chatProvider.notifier).clear();
    await ref.read(pairingProvider.notifier).unpair();
    ref.read(tabProvider.notifier).select(HomeTab.chat);
  }
}

/// The passive entry to the minions list: no fetch when Status builds.
class _MinionsEntry extends StatelessWidget {
  const _MinionsEntry();

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: 'Registered minions',
      child: CortexCard(
        // A ListTile paints its ink on the nearest Material, and the card's
        // own background would hide it.
        child: Material(
          color: Colors.transparent,
          child: ListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Registered minions'),
            subtitle: const Text(
              'Which sensors are up, and when they were last seen.',
            ),
            trailing: Icon(
              Icons.chevron_right,
              color: context.cortex.textMuted,
              size: CortexSpace.lg,
            ),
            onTap: () => Navigator.of(context).push(
              MaterialPageRoute<void>(builder: (_) => const MinionsScreen()),
            ),
          ),
        ),
      ),
    );
  }
}

/// The paired address, and the one button that removes it.
class _PairingCard extends StatelessWidget {
  const _PairingCard({required this.baseUrl, required this.onUnpair});

  final String baseUrl;
  final VoidCallback onUnpair;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return CortexCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Mascot(state: MascotState.idle, size: MascotSize.inline),
              const SizedBox(width: CortexSpace.md),
              const Expanded(child: CortexSectionLabel('Paired with')),
            ],
          ),
          const SizedBox(height: CortexSpace.sm),
          SelectableText(
            baseUrl,
            style: context.cortexText.bodyMedium?.copyWith(
              fontFamily: CortexType.mono.fontFamily,
            ),
          ),
          const SizedBox(height: CortexSpace.sm),
          Align(
            alignment: Alignment.centerLeft,
            child: OutlinedButton(
              onPressed: onUnpair,
              style: OutlinedButton.styleFrom(foregroundColor: colors.danger),
              child: const Text('Unpair'),
            ),
          ),
        ],
      ),
    );
  }
}

/// One health component: status dot, name, latency, error.
class ComponentRow extends StatelessWidget {
  const ComponentRow({required this.component, this.roundTrip, this.trend, super.key});

  final HealthComponent component;

  /// The app's own round trip, shown when the server reports no per-component
  /// latency for this row.
  final Duration? roundTrip;

  /// The derived history caption, when at least two checks were buffered.
  final ComponentTrend? trend;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final trend = this.trend;
    final color = switch (component.status) {
      'healthy' => colors.success,
      'unhealthy' => colors.danger,
      _ => colors.neutral,
    };
    final latency = component.latencyMs != null
        ? formatDuration(component.latencyMs)
        : (roundTrip == null ? '' : '${roundTrip!.inMilliseconds} ms');
    return CortexCard(
      padding: const EdgeInsets.symmetric(
        horizontal: CortexSpace.lg,
        vertical: CortexSpace.md,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(child: StatusDot(color: color, label: component.name)),
              if (latency.isNotEmpty)
                Text(latency, style: context.cortexText.labelSmall),
            ],
          ),
          if (trend != null) ...[
            const SizedBox(height: CortexSpace.xs),
            Text(
              trendCaption(trend),
              style: context.cortexText.labelSmall?.copyWith(color: colors.textMuted),
            ),
          ],
        ],
      ),
    );
  }
}
