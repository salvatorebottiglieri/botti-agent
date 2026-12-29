/// The pieces a turn is made of: text runs, tool cards, the thinking state,
/// and the frozen ask/consent/error cards.
library;

import 'dart:convert';

import 'package:flutter/material.dart';

import '../../api/consent.dart';
import '../../../design/components.dart';
import '../../../design/mascot.dart';
import '../../../design/theme.dart';
import '../../../design/tokens.dart';
import '../../state/chat_state.dart';
import '../format.dart';
import 'markdown_view.dart';

/// A run of response text, rendered as the markdown the model writes, with the
/// streaming caret at its end.
class TextRun extends StatelessWidget {
  const TextRun({required this.part, required this.streaming, super.key});

  final TextPart part;

  /// Whether the caret belongs to this run: the turn is live and this is the
  /// last part.
  final bool streaming;

  @override
  Widget build(BuildContext context) {
    return CortexEnterOnce(
      from: 1,
      child: MarkdownText(text: part.text, caret: streaming),
    );
  }
}

/// The thinking state: shown where the answer will be, never as an empty
/// bubble.
class ThinkingRow extends StatelessWidget {
  const ThinkingRow({super.key});

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return Semantics(
      liveRegion: true,
      label: 'Cortex is thinking',
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Mascot(state: MascotState.thinking, size: MascotSize.inline),
          const SizedBox(width: CortexSpace.md),
          Flexible(
            child: Text(
              'Thinking…',
              style: context.cortexText.bodyMedium?.copyWith(
                color: colors.textSecondary,
                fontStyle: FontStyle.italic,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// One tool call, inline: it grows on `tool_start`, resolves in place on
/// `tool_done`, and expands its output on tap.
///
/// The card is its own `StatefulWidget` behind a `RepaintBoundary`, keyed by
/// the part id, so resolving a call repaints that card and nothing else.
class ToolCard extends StatefulWidget {
  const ToolCard({required this.part, super.key});

  final ToolPart part;

  @override
  State<ToolCard> createState() => _ToolCardState();
}

class _ToolCardState extends State<ToolCard> {
  bool _expanded = false;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final part = widget.part;
    final accent = !part.resolved
        ? colors.accent
        : part.failed
        ? colors.danger
        : colors.success;
    final summary = firstLine(part.outcomeText);

    return RepaintBoundary(
      child: CortexEnterOnce(
        child: CortexCard(
          accent: accent,
          padding: const EdgeInsets.all(CortexSpace.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              InkWell(
                onTap: () => setState(() => _expanded = !_expanded),
                borderRadius: BorderRadius.circular(CortexRadius.md),
                child: Semantics(
                  label: _semantics(part),
                  button: summary.isNotEmpty,
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      vertical: CortexSpace.xs,
                    ),
                    child: Row(
                      children: [
                        _ToolStatus(
                          resolved: part.resolved,
                          failed: part.failed,
                        ),
                        const SizedBox(width: CortexSpace.md),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                humanToolName(part.toolName),
                                style: context.cortexText.labelLarge,
                                overflow: TextOverflow.ellipsis,
                              ),
                              if (summary.isNotEmpty)
                                Text(
                                  summary,
                                  style: context.cortexText.bodySmall,
                                  maxLines: _expanded ? null : 1,
                                  overflow: _expanded
                                      ? null
                                      : TextOverflow.ellipsis,
                                ),
                            ],
                          ),
                        ),
                        if (part.durationMs != null)
                          Text(
                            formatDuration(part.durationMs),
                            style: context.cortexText.labelSmall,
                          ),
                        if (summary.isNotEmpty)
                          AnimatedRotation(
                            turns: _expanded ? 0.5 : 0,
                            duration: CortexMotion.fast,
                            child: Icon(
                              Icons.expand_more,
                              size: CortexSpace.lg,
                              color: colors.textMuted,
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
              ),
              if (_expanded && (part.arguments?.isNotEmpty ?? false))
                Padding(
                  padding: const EdgeInsets.only(top: CortexSpace.sm),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Arguments', style: context.cortexText.labelSmall),
                      const SizedBox(height: CortexSpace.xs),
                      Container(
                        width: double.infinity,
                        padding: const EdgeInsets.all(CortexSpace.md),
                        decoration: BoxDecoration(
                          color: colors.canvas,
                          borderRadius: BorderRadius.circular(CortexRadius.sm),
                          border: Border.all(
                            color: colors.outline,
                            width: CortexSize.hairline,
                          ),
                        ),
                        child: SelectableText(
                          jsonEncode(part.arguments),
                          style: context.cortexText.bodySmall?.copyWith(
                            fontFamily: CortexType.mono.fontFamily,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              if (_expanded && (part.output ?? '').trim().isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: CortexSpace.sm),
                  child: Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(CortexSpace.md),
                    decoration: BoxDecoration(
                      color: colors.canvas,
                      borderRadius: BorderRadius.circular(CortexRadius.sm),
                      border: Border.all(
                        color: colors.outline,
                        width: CortexSize.hairline,
                      ),
                    ),
                    child: SelectableText(
                      part.output ?? '',
                      style: context.cortexText.bodySmall?.copyWith(
                        fontFamily: CortexType.mono.fontFamily,
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  static String _semantics(ToolPart part) {
    final outcome = !part.resolved
        ? 'running'
        : part.failed
        ? 'failed'
        : 'succeeded';
    final duration = part.durationMs == null
        ? ''
        : ', took ${formatDuration(part.durationMs)}';
    return 'Tool ${humanToolName(part.toolName)}, $outcome$duration';
  }
}

class _ToolStatus extends StatelessWidget {
  const _ToolStatus({required this.resolved, required this.failed});

  final bool resolved;
  final bool failed;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    if (!resolved) {
      return SizedBox(
        width: CortexSpace.lg,
        height: CortexSpace.lg,
        child: CircularProgressIndicator(
          strokeWidth: CortexSize.caretWidth,
          color: colors.accent,
        ),
      );
    }
    return Icon(
      failed ? Icons.close_rounded : Icons.check_rounded,
      size: CortexSpace.lg,
      color: failed ? colors.danger : colors.success,
    );
  }
}

/// The loop's clarifying question: its options are tappable, and the composer
/// stays available for a free-text answer.
class AskUserCard extends StatelessWidget {
  const AskUserCard({required this.part, required this.onAnswer, super.key});

  final AskUserPart part;

  /// Called with the exact label to send as the next message.
  final ValueChanged<String>? onAnswer;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return CortexCard(
      raised: true,
      accent: part.answered ? colors.outline : colors.accent,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Mascot(state: MascotState.idle, size: MascotSize.inline),
              const SizedBox(width: CortexSpace.md),
              const CortexSectionLabel('Cortex asks'),
            ],
          ),
          const SizedBox(height: CortexSpace.md),
          Text(part.question, style: context.cortexText.titleMedium),
          if (part.options.isNotEmpty) ...[
            const SizedBox(height: CortexSpace.md),
            Wrap(
              spacing: CortexSpace.sm,
              runSpacing: CortexSpace.sm,
              children: [
                for (final option in part.options)
                  CortexChip(
                    label: option,
                    onPressed: part.answered
                        ? null
                        : () => onAnswer?.call(option),
                  ),
              ],
            ),
          ],
          const SizedBox(height: CortexSpace.sm),
          Text(
            part.answered
                ? 'Answer sent: ${part.answer}'
                : 'Or write your own answer below.',
            style: context.cortexText.bodySmall,
          ),
        ],
      ),
    );
  }
}

/// The pending-consent read for a reopened session: a card with a spinner and
/// one sentence, never a card with guessed options.
class ConsentCheckingCard extends StatelessWidget {
  const ConsentCheckingCard({super.key});

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return CortexCard(
      raised: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const CortexSectionLabel('Consent'),
          const SizedBox(height: CortexSpace.md),
          Row(
            children: [
              SizedBox(
                width: CortexSpace.lg,
                height: CortexSpace.lg,
                child: CircularProgressIndicator(
                  strokeWidth: CortexSize.caretWidth,
                  color: colors.accent,
                ),
              ),
              const SizedBox(width: CortexSpace.md),
              Expanded(
                child: Semantics(
                  liveRegion: true,
                  child: Text(
                    'Checking for a pending consent…',
                    style: context.cortexText.bodyMedium,
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// A pending host call: a frozen card in the conversation, not a modal.
///
/// The options are the server's [ConsentPart.options], in the order it gave
/// them; [consentOptions] is only the fallback when the response carried none.
/// The label is what gets sent.
class ConsentCardView extends StatelessWidget {
  const ConsentCardView({
    required this.part,
    required this.onAnswer,
    super.key,
  });

  final ConsentPart part;
  final ValueChanged<String>? onAnswer;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return CortexCard(
      raised: true,
      accent: part.answered ? colors.outline : colors.warning,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                Icons.shield_outlined,
                color: colors.warning,
                size: CortexSpace.xl,
              ),
              const SizedBox(width: CortexSpace.md),
              const Expanded(child: CortexSectionLabel('Consent needed')),
            ],
          ),
          const SizedBox(height: CortexSpace.md),
          Text(part.question, style: context.cortexText.titleMedium),
          const SizedBox(height: CortexSpace.xs),
          Text(
            'Pending call: ${part.toolName}',
            style: context.cortexText.bodySmall?.copyWith(
              fontFamily: CortexType.mono.fontFamily,
            ),
          ),
          const SizedBox(height: CortexSpace.md),
          Wrap(
            spacing: CortexSpace.sm,
            runSpacing: CortexSpace.sm,
            children: [
              for (final option in part.options.isEmpty ? consentOptions : part.options)
                CortexChip(
                  label: option,
                  onPressed: part.answered
                      ? null
                      : () => onAnswer?.call(option),
                ),
            ],
          ),
          const SizedBox(height: CortexSpace.sm),
          Text(
            part.answered
                ? 'Answer sent: ${part.answer}'
                : 'Nothing runs until you answer. The call is re-issued verbatim if you approve.',
            style: context.cortexText.bodySmall,
          ),
        ],
      ),
    );
  }
}

/// An `error` frame: the code, the text, and a retry that keeps the session.
class ErrorCardView extends StatelessWidget {
  const ErrorCardView({required this.part, this.onRetry, super.key});

  final ErrorPart part;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return CortexCard(
      accent: colors.danger,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                Icons.error_outline,
                color: colors.danger,
                size: CortexSpace.xl,
              ),
              const SizedBox(width: CortexSpace.md),
              Expanded(
                child: Text(
                  part.headline,
                  style: context.cortexText.labelLarge,
                ),
              ),
            ],
          ),
          if (part.message.isNotEmpty) ...[
            const SizedBox(height: CortexSpace.sm),
            SelectableText(part.message, style: context.cortexText.bodyMedium),
          ],
          if (onRetry != null) ...[
            const SizedBox(height: CortexSpace.sm),
            Align(
              alignment: Alignment.centerLeft,
              child: OutlinedButton(
                onPressed: onRetry,
                child: const Text('Retry'),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
