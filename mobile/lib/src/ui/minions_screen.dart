/// The read-only minions surface: the list and one minion's detail.
library;

import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/cortex_api.dart';
import '../api/models.dart';
import '../../design/components.dart';
import '../../design/mascot.dart';
import '../../design/theme.dart';
import '../../design/tokens.dart';
import '../state/providers.dart';
import 'format.dart';

const String _listReadOnlyNote =
    'Read-only: this screen lists minions and opens their detail. '
    'Tokens and config stay in the CLI / admin page.';

/// `online` is success, every other opaque state word is neutral.
Color minionStateColor(BuildContext context, String state) {
  final colors = context.cortex;
  return state == 'online' ? colors.success : colors.neutral;
}

/// The relative last heartbeat, or "never" when none was recorded.
String minionLastSeen(Minion minion) =>
    minion.lastHeartbeatAt == null ? 'never' : formatRelative(minion.lastHeartbeatAt);

/// Version text for detail rows and semantics; null reads "unknown".
String minionVersionLabel(Minion minion) => minion.minionVersion ?? 'unknown';

String _typeAndVersion(Minion minion) {
  final version = minion.minionVersion;
  return version == null
      ? '${minion.minionType} · version unknown'
      : '${minion.minionType} · v$version';
}

String _errorMessage(Object? error) =>
    error is CortexApiException ? error.message : '$error';

String _metadataValue(Object? value) => value is String ? value : jsonEncode(value);

/// The registered minions, in the server's order.
class MinionsScreen extends ConsumerWidget {
  const MinionsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final minions = ref.watch(minionsProvider);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Minions'),
        actions: [
          IconButton(
            tooltip: 'Refresh minions',
            icon: const Icon(Icons.refresh),
            constraints: const BoxConstraints(
              minWidth: CortexSize.touchTarget,
              minHeight: CortexSize.touchTarget,
            ),
            onPressed: () => ref.read(minionsProvider.notifier).refresh(),
          ),
        ],
      ),
      body: SafeArea(child: _body(context, ref, minions)),
    );
  }

  Widget _body(
    BuildContext context,
    WidgetRef ref,
    AsyncValue<List<Minion>> minions,
  ) {
    if (minions.isLoading && !minions.hasValue) {
      return const Center(child: CircularProgressIndicator());
    }
    if (minions.hasError && !minions.hasValue) {
      return _refreshable(
        onRefresh: () => ref.read(minionsProvider.notifier).refresh(),
        child: CortexEmptyState(
          mascotState: MascotState.error,
          title: 'The minion list did not load',
          body: _errorMessage(minions.error),
          actionLabel: 'Try again',
          onAction: () => ref.read(minionsProvider.notifier).refresh(),
        ),
      );
    }
    final rows = minions.value ?? const <Minion>[];
    if (rows.isEmpty) {
      return _refreshable(
        onRefresh: () => ref.read(minionsProvider.notifier).refresh(),
        child: CortexEmptyState(
          mascotState: MascotState.idle,
          title: 'No minions registered',
          body: 'A minion appears here once Cortex has a registration for it. '
              'Refresh when one has reported in.',
          actionLabel: 'Try again',
          onAction: () => ref.read(minionsProvider.notifier).refresh(),
        ),
      );
    }
    return RefreshIndicator(
      onRefresh: () => ref.read(minionsProvider.notifier).refresh(),
      child: ListView(
        padding: const EdgeInsets.fromLTRB(
          CortexSpace.pageGutter,
          CortexSpace.md,
          CortexSpace.pageGutter,
          CortexSpace.xxxl,
        ),
        children: [
          for (final minion in rows) ...[
            MinionTile(minion: minion),
            const SizedBox(height: CortexSpace.sm),
          ],
          const SizedBox(height: CortexSpace.sm),
          Text(
            _listReadOnlyNote,
            textAlign: TextAlign.center,
            style: context.cortexText.bodySmall,
          ),
        ],
      ),
    );
  }

  Widget _refreshable({
    required Future<void> Function() onRefresh,
    required Widget child,
  }) {
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: LayoutBuilder(
        builder: (context, constraints) => SingleChildScrollView(
          physics: const AlwaysScrollableScrollPhysics(),
          child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: constraints.maxHeight),
            child: child,
          ),
        ),
      ),
    );
  }
}

/// One minion in the list: id, type and version, state word plus dot, last seen.
class MinionTile extends StatelessWidget {
  const MinionTile({required this.minion, super.key});

  final Minion minion;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final stateColor = minionStateColor(context, minion.state);
    final version = minionVersionLabel(minion);
    final lastSeen = minionLastSeen(minion);
    return Semantics(
      button: true,
      label: 'Minion ${minion.minionId}, ${minion.minionType}, version $version, '
          '${minion.state}, last seen $lastSeen',
      child: CortexCard(
        padding: const EdgeInsets.all(CortexSpace.lg),
        child: Material(
          color: Colors.transparent,
          child: InkWell(
            onTap: () => Navigator.of(context).push(
              MaterialPageRoute<void>(
                builder: (_) => MinionDetailScreen(minionId: minion.minionId),
              ),
            ),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: CortexSize.touchTarget),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          minion.minionId,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: CortexType.mono.copyWith(color: colors.textPrimary),
                        ),
                        const SizedBox(height: CortexSpace.xxs),
                        Text(
                          _typeAndVersion(minion),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: context.cortexText.bodySmall,
                        ),
                        const SizedBox(height: CortexSpace.xs),
                        Wrap(
                          spacing: CortexSpace.sm,
                          runSpacing: CortexSpace.xxs,
                          crossAxisAlignment: WrapCrossAlignment.center,
                          children: [
                            StatusDot(color: stateColor, label: minion.state),
                            Text(lastSeen, style: context.cortexText.labelSmall),
                          ],
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: CortexSpace.sm),
                  Icon(Icons.chevron_right, color: colors.textMuted, size: CortexSpace.lg),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// One minion, read-only: state, identity, timeline and metadata.
class MinionDetailScreen extends ConsumerStatefulWidget {
  const MinionDetailScreen({required this.minionId, super.key});

  final String minionId;

  @override
  ConsumerState<MinionDetailScreen> createState() => _MinionDetailScreenState();
}

class _MinionDetailScreenState extends ConsumerState<MinionDetailScreen> {
  /// Captured before dispose: the controller refuses state writes after the
  /// screen is gone via its own `ref.mounted` guard, and holds no timer.
  late final MinionDetailController _controller = ref.read(minionDetailProvider.notifier);

  @override
  void initState() {
    super.initState();
    Future<void>.microtask(() => _controller.open(widget.minionId));
  }

  Future<void> _refresh() => _controller.refresh(widget.minionId);

  @override
  Widget build(BuildContext context) {
    final detail = ref.watch(minionDetailProvider);
    return Scaffold(
      appBar: AppBar(
        title: Text(
          widget.minionId,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: CortexType.mono.copyWith(color: context.cortex.textPrimary),
        ),
        actions: [
          IconButton(
            tooltip: 'Refresh minion',
            icon: const Icon(Icons.refresh),
            constraints: const BoxConstraints(
              minWidth: CortexSize.touchTarget,
              minHeight: CortexSize.touchTarget,
            ),
            onPressed: _refresh,
          ),
        ],
      ),
      body: SafeArea(child: _body(context, detail)),
    );
  }

  Widget _body(BuildContext context, MinionDetailState detail) {
    final minion = detail.minion;
    if (minion == null && detail.loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (detail.notFound) {
      return CortexEmptyState(
        mascotState: MascotState.error,
        title: 'Minion not found',
        body: 'This minion is no longer registered with Cortex.',
        actionLabel: 'Back to the list',
        onAction: () => Navigator.of(context).pop(),
      );
    }
    if (minion == null) {
      if (detail.error != null) {
        return CortexEmptyState(
          mascotState: MascotState.error,
          title: 'The minion did not load',
          body: detail.error!,
          actionLabel: 'Try again',
          onAction: _refresh,
        );
      }
      return const Center(child: CircularProgressIndicator());
    }
    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        padding: const EdgeInsets.all(CortexSpace.pageGutter),
        children: [
          if (detail.error != null) ...[
            CortexBanner(
              message: detail.error!,
              tone: BannerTone.danger,
              actionLabel: 'Try again',
              onAction: _refresh,
            ),
            const SizedBox(height: CortexSpace.lg),
          ],
          _StateBanner(minion: minion),
          const SizedBox(height: CortexSpace.lg),
          const CortexSectionLabel('Identity'),
          const SizedBox(height: CortexSpace.sm),
          _IdentityCard(minion: minion),
          const SizedBox(height: CortexSpace.lg),
          const CortexSectionLabel('Timeline'),
          const SizedBox(height: CortexSpace.sm),
          _TimelineCard(minion: minion),
          if (minion.metadata.isNotEmpty) ...[
            const SizedBox(height: CortexSpace.lg),
            const CortexSectionLabel('Metadata'),
            const SizedBox(height: CortexSpace.sm),
            _MetadataCard(minion: minion),
          ],
        ],
      ),
    );
  }
}

/// Identity rows for the detail: id, type, version and state.
class _IdentityCard extends StatelessWidget {
  const _IdentityCard({required this.minion});

  final Minion minion;

  @override
  Widget build(BuildContext context) {
    return CortexCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _DetailRow(label: 'minion_id', value: minion.minionId, mono: true),
          _DetailRow(label: 'type', value: minion.minionType),
          _DetailRow(label: 'version', value: minionVersionLabel(minion)),
          _DetailRow(label: 'state', value: minion.state),
        ],
      ),
    );
  }
}

/// Timeline rows for the detail: registration, heartbeat and IP.
class _TimelineCard extends StatelessWidget {
  const _TimelineCard({required this.minion});

  final Minion minion;

  @override
  Widget build(BuildContext context) {
    return CortexCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _DetailRow(
            label: 'registered',
            value: minion.registeredAt == null
                ? 'unknown'
                : formatRelative(minion.registeredAt),
          ),
          _DetailRow(label: 'last heartbeat', value: minionLastSeen(minion)),
          _DetailRow(
            label: 'last known IP',
            value: minion.lastKnownIp ?? 'unknown',
            mono: true,
          ),
        ],
      ),
    );
  }
}

/// The metadata key/value card, rendered only when the map is non-empty.
class _MetadataCard extends StatelessWidget {
  const _MetadataCard({required this.minion});

  final Minion minion;

  @override
  Widget build(BuildContext context) {
    return CortexCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final entry in minion.metadata.entries)
            Padding(
              padding: const EdgeInsets.only(bottom: CortexSpace.sm),
              child: Text(
                '${entry.key}: ${_metadataValue(entry.value)}',
                style: context.cortexText.bodyMedium,
              ),
            ),
        ],
      ),
    );
  }
}

/// The state banner at the top of the detail: dot, state word and a fact.
class _StateBanner extends StatelessWidget {
  const _StateBanner({required this.minion});

  final Minion minion;

  @override
  Widget build(BuildContext context) {
    return CortexCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          StatusDot(
            color: minionStateColor(context, minion.state),
            label: minion.state,
          ),
          const SizedBox(height: CortexSpace.xs),
          Text(
            minion.lastHeartbeatAt == null
                ? 'no heartbeat recorded yet'
                : 'reported by the server for this minion',
            style: context.cortexText.bodySmall,
          ),
        ],
      ),
    );
  }
}

/// One labelled value in an Identity or Timeline card.
class _DetailRow extends StatelessWidget {
  const _DetailRow({required this.label, required this.value, this.mono = false});

  final String label;
  final String value;
  final bool mono;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: CortexSpace.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: context.cortexText.labelSmall),
          const SizedBox(height: CortexSpace.xxs),
          Text(
            value,
            style: mono
                ? CortexType.mono.copyWith(color: context.cortex.textPrimary)
                : context.cortexText.bodyMedium,
          ),
        ],
      ),
    );
  }
}
