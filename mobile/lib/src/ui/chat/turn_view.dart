/// One turn on screen: the user's message, then the parts the stream built.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../design/theme.dart';
import '../../../design/tokens.dart';
import '../../state/chat_controller.dart';
import '../../state/chat_state.dart';
import '../format.dart';
import 'parts.dart';
import 'reasoning_block.dart';

/// A whole turn: the user's line, then the assistant's parts in arrival order.
class TurnView extends ConsumerWidget {
  const TurnView({required this.turn, super.key});

  final Turn turn;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final controller = ref.read(chatProvider.notifier);
    final colors = context.cortex;
    final lastIndex = turn.parts.length - 1;
    final liveCaret = turn.status == TurnStatus.streaming;

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: CortexSpace.partGap),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (turn.userMessage.isNotEmpty)
            Align(
              alignment: Alignment.centerRight,
              child: Container(
                constraints: const BoxConstraints(maxWidth: CortexSize.maxContentWidth),
                padding: const EdgeInsets.symmetric(
                  horizontal: CortexSpace.lg,
                  vertical: CortexSpace.md,
                ),
                decoration: BoxDecoration(
                  color: colors.accentSoft,
                  borderRadius: BorderRadius.circular(CortexRadius.lg),
                ),
                child: SelectableText(
                  turn.userMessage,
                  style: context.cortexText.bodyLarge,
                ),
              ),
            ),
          if (turn.userMessage.isNotEmpty) const SizedBox(height: CortexSpace.partGap),
          if (turn.reasoning.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: CortexSpace.partGap),
              child: ReasoningBlock(
                reasoning: turn.reasoning,
                live: turn.streaming && !turn.parts.any((p) => p is TextPart),
              ),
            ),
          for (var i = 0; i < turn.parts.length; i++)
            Padding(
              key: ValueKey<String>(turn.parts[i].id),
              padding: const EdgeInsets.only(bottom: CortexSpace.partGap),
              child: _PartView(
                part: turn.parts[i],
                streamingCaret: liveCaret && i == lastIndex,
                onAnswer: (label) => controller.answer(turn, turn.parts[i], label),
                onRetry: controller.retryLast,
              ),
            ),
          if (turn.thinking) const Padding(padding: EdgeInsets.only(bottom: CortexSpace.partGap), child: ThinkingRow()),
          if (turn.awaitingAnswer && !turn.parts.any((p) => p is AskUserPart || p is ConsentPart))
            const ThinkingRow(),
          if (turn.note != null && turn.status != TurnStatus.disconnected)
            Padding(
              padding: const EdgeInsets.only(bottom: CortexSpace.partGap),
              child: Text(turn.note!, style: context.cortexText.bodySmall),
            ),
          if (turn.done != null) _DoneFooter(done: turn.done!),
        ],
      ),
    );
  }
}

class _PartView extends StatelessWidget {
  const _PartView({
    required this.part,
    required this.streamingCaret,
    required this.onAnswer,
    required this.onRetry,
  });

  final TurnPart part;
  final bool streamingCaret;
  final ValueChanged<String> onAnswer;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    // A local, because a public field is not promoted by a type pattern.
    final part = this.part;
    return switch (part) {
      TextPart() => TextRun(part: part, streaming: streamingCaret),
      ToolPart() => ToolCard(part: part),
      AskUserPart() => AskUserCard(part: part, onAnswer: onAnswer),
      ConsentPart() => ConsentCardView(part: part, onAnswer: onAnswer),
      ErrorPart() => ErrorCardView(part: part, onRetry: onRetry),
    };
  }
}

/// The `done` frame's metadata, in one quiet line under the turn.
class _DoneFooter extends StatelessWidget {
  const _DoneFooter({required this.done});

  final DoneInfo done;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final tools = done.toolCalls.isEmpty
        ? 'no tools'
        : 'tools: ${done.toolCalls.map(humanToolName).join(', ')}';
    return Text(
      '${done.iterations} ${done.iterations == 1 ? 'iteration' : 'iterations'} · $tools',
      style: context.cortexText.labelSmall?.copyWith(color: colors.textMuted),
    );
  }
}
