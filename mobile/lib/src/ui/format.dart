/// Small formatters shared by screens: durations, relative times, tool names.
library;

/// A wall-clock time as `HH:mm`, in the device's local timezone.
String formatClock(DateTime? time) {
  if (time == null) return '';
  final local = time.toLocal();
  String two(int value) => value.toString().padLeft(2, '0');
  return '${two(local.hour)}:${two(local.minute)}';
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
