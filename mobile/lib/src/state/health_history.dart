/// Per-component health history: a bounded in-memory sample buffer and the
/// derived trend summary Status shows under each component row.
library;

import '../api/models.dart';

/// The behaviour's named constants: how many checks a component keeps, and how
/// small a latency movement reads as unchanged.
abstract final class CortexHealthHistory {
  static const int capacity = 12;
  static const double minLatencyDeltaMs = 0.5;
}

/// One observed sample of a component.
class HealthSample {
  const HealthSample({required this.status, this.latencyMs, required this.observedAt});

  final String status;
  final double? latencyMs;
  final DateTime observedAt;
}

/// Whether latency got faster, slower, or stayed within the threshold.
enum LatencyTrend { faster, slower, unchanged }

/// The derived summary of a component's buffered samples.
class ComponentTrend {
  const ComponentTrend({
    required this.checks,
    required this.status,
    this.lastChangeAgo,
    this.previousStatus,
    this.latencyDeltaMs,
    this.latencyTrend,
  });

  final int checks;
  final String status;
  final int? lastChangeAgo;
  final String? previousStatus;
  final double? latencyDeltaMs;
  final LatencyTrend? latencyTrend;
}

/// The bounded per-component history.
class HealthHistory {
  const HealthHistory([
    this._byComponent = const <String, List<HealthSample>>{},
  ]);

  final Map<String, List<HealthSample>> _byComponent;

  /// The buffered samples for [name], oldest first; empty when unknown.
  List<HealthSample> samplesFor(String name) =>
      _byComponent[name] ?? const <HealthSample>[];

  /// A new history with one sample per component named in [health].
  ///
  /// Missing components keep their existing lists, and an answer with no
  /// components leaves the history untouched. Each touched list keeps at most
  /// [CortexHealthHistory.capacity] samples, dropping the oldest.
  HealthHistory record(Health health, {DateTime? observedAt}) {
    if (health.components.isEmpty) return this;
    final observed = observedAt ?? DateTime.now();
    final next = <String, List<HealthSample>>{..._byComponent};
    for (final component in health.components.values) {
      final sample = HealthSample(
        status: component.status,
        latencyMs: component.latencyMs,
        observedAt: observed,
      );
      final existing = next[component.name] ?? const <HealthSample>[];
      final appended = <HealthSample>[...existing, sample];
      next[component.name] = appended.length > CortexHealthHistory.capacity
          ? appended.sublist(appended.length - CortexHealthHistory.capacity)
          : appended;
    }
    return HealthHistory(next);
  }

  /// An empty history; the original is untouched.
  HealthHistory clear() => const HealthHistory();

  /// The derived trend for [name], or null with fewer than two samples.
  ComponentTrend? trendFor(String name) {
    final samples = _byComponent[name];
    if (samples == null || samples.length < 2) return null;
    final latest = samples.last;
    final previous = samples[samples.length - 2];

    int? lastChangeAgo;
    String? previousStatus;
    for (var i = samples.length - 1; i >= 1; i--) {
      if (samples[i].status != samples[i - 1].status) {
        lastChangeAgo = samples.length - i;
        previousStatus = samples[i - 1].status;
        break;
      }
    }

    double? latencyDeltaMs;
    if (latest.latencyMs != null && previous.latencyMs != null) {
      latencyDeltaMs = latest.latencyMs! - previous.latencyMs!;
    }

    LatencyTrend? latencyTrend;
    if (latencyDeltaMs != null) {
      if (latencyDeltaMs.abs() < CortexHealthHistory.minLatencyDeltaMs) {
        latencyTrend = LatencyTrend.unchanged;
      } else if (latencyDeltaMs < 0) {
        latencyTrend = LatencyTrend.faster;
      } else {
        latencyTrend = LatencyTrend.slower;
      }
    }

    return ComponentTrend(
      checks: samples.length,
      status: latest.status,
      lastChangeAgo: lastChangeAgo,
      previousStatus: previousStatus,
      latencyDeltaMs: latencyDeltaMs,
      latencyTrend: latencyTrend,
    );
  }
}
