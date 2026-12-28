/// The mascot wired to the app: its state follows the loop, and a state change
/// is a haptic accent, when the system allows one.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../design/mascot.dart';
import '../platform/haptics.dart';
import '../state/chat_state.dart';
import '../state/chat_controller.dart';
import '../state/providers.dart';

/// The chat's presence, as a mascot state.
MascotState presenceState(ChatState chat) {
  final turn = chat.lastTurn;
  if (turn == null) return MascotState.idle;
  return switch (turn.status) {
    TurnStatus.streaming || TurnStatus.resuming =>
      turn.parts.any((part) => part is ToolPart && !part.resolved)
          ? MascotState.acting
          : MascotState.thinking,
    TurnStatus.awaitingAnswer => MascotState.idle,
    TurnStatus.failed || TurnStatus.disconnected => MascotState.error,
    TurnStatus.complete || TurnStatus.incomplete => MascotState.idle,
  };
}

/// The header's mascot: the loop's state, with a haptic accent on each change
/// that the system's haptics setting permits.
class PresenceMascot extends ConsumerWidget {
  const PresenceMascot({this.size = MascotSize.inline, super.key});

  final MascotSize size;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(chatProvider.select(presenceState));
    return Mascot(
      state: state,
      size: size,
      onStateChanged: (_) => ref.read(hapticsProvider).pulse(HapticPulse.light),
    );
  }
}
