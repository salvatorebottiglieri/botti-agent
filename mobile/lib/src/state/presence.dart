/// The mascot's presence derived from the chat loop: one mapping shared by
/// the UI mascot and the home-widget publisher.
library;

import '../../design/mascot.dart';
import 'chat_state.dart';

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
