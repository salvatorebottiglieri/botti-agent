/// Small formatters shared by screens: durations, relative times, tool names.
library;

import '../state/health_history.dart';

/// A wall-clock time as `HH:mm`, in the device's local timezone.
String formatClock(DateTime time) {
  final local = time.toLocal();
  String two(int value) => value.toString().padLeft(2, '0');
  return '${two(local.hour)}:${two(local.minute)}';
}

/// The one-line health history caption under a component row.
///
/// The status part is the last buffered change when there is one, or how long
/// the latest status has held; the latency suffix is the movement against the
/// previous check and is omitted when either sample has no server latency.
String trendCaption(ComponentTrend trend) {
  final ago = trend.lastChangeAgo;
  final previous = trend.previousStatus;
  final statusPart = ago != null && previous != null
      ? 'last change: $previous → ${trend.status}, '
          '$ago ${ago == 1 ? 'check' : 'checks'} ago'
      : 'stable ${trend.status} for ${trend.checks} '
          '${trend.checks == 1 ? 'check' : 'checks'}';
  final delta = trend.latencyDeltaMs;
  final latencyTrend = trend.latencyTrend;
  if (delta == null || latencyTrend == null) return statusPart;
  final suffix = switch (latencyTrend) {
    LatencyTrend.unchanged => 'unchanged',
    LatencyTrend.faster => '${formatDuration(delta.abs())} faster',
    LatencyTrend.slower => '${formatDuration(delta.abs())} slower',
  };
  return '$statusPart · $suffix';
}

/// A tool's execution time: milliseconds under a second, seconds above it.
String formatDuration(double? milliseconds) {
  if (milliseconds == null) return '';
  if (milliseconds < 1000) return '${milliseconds.round()} ms';
  return '${(milliseconds / 1000).toStringAsFixed(1)} s';
}

/// "just now", "4 min ago", "2 h ago", "3 d ago" — coarse on purpose, because a
/// session list does not need seconds.
String formatRelative(DateTime? time, {DateTime? now}) {
  if (time == null) return 'unknown';
  final reference = now ?? DateTime.now();
  final delta = reference.difference(time.toLocal());
  if (delta.isNegative || delta.inSeconds < 45) return 'just now';
  if (delta.inMinutes < 60) return '${delta.inMinutes} min ago';
  if (delta.inHours < 24) return '${delta.inHours} h ago';
  return '${delta.inDays} d ago';
}

/// `file_read` reads as "file read" in a sentence, keeps its wire name as data.
String humanToolName(String name) => name.replaceAll('_', ' ');

/// One line of a tool's output, collapsed for the card's closed state.
String firstLine(String? text, {int maxChars = 140}) {
  if (text == null) return '';
  final line = text.trim().split('\n').first.trim();
  if (line.length <= maxChars) return line;
  return '${line.substring(0, maxChars)}…';
}
