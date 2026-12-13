/// The model's reasoning, kept out of the answer and folded away.
///
/// The server delivers reasoning inline as a `thinking…</think>` block inside
/// the content (`src/cortex/llm/providers/openai.py`); `ThinkSplitter` takes it
/// out of the text, and this is where it lands: a quiet row above the answer,
/// closed by default, opening into a muted panel. Same contract as the web
/// client's `.think-toggle`, with the app's own motion.
library;

import 'package:flutter/material.dart';

import '../../../design/theme.dart';
import '../../../design/tokens.dart';

/// Reasoning for one turn: a header row that toggles a panel.
class ReasoningBlock extends StatefulWidget {
  const ReasoningBlock({
    required this.reasoning,
    required this.live,
    super.key,
  });

  /// Everything the model thought for this turn, already split out of the text.
  final String reasoning;

  /// Whether more reasoning is still arriving: the row breathes and says so.
  final bool live;

  @override
  State<ReasoningBlock> createState() => _ReasoningBlockState();
}

class _ReasoningBlockState extends State<ReasoningBlock> with SingleTickerProviderStateMixin {
  late final AnimationController _breath = AnimationController(
    vsync: this,
    duration: CortexMotion.caretBlink,
  );
  bool _open = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncBreath();
  }

  @override
  void didUpdateWidget(covariant ReasoningBlock oldWidget) {
    super.didUpdateWidget(oldWidget);
    _syncBreath();
  }

  /// The breath is decoration: it runs only while reasoning arrives and only
  /// when the system has not asked for less motion.
  void _syncBreath() {
    final breathe = widget.live && !MediaQuery.disableAnimationsOf(context);
    if (breathe) {
      if (!_breath.isAnimating) _breath.repeat(reverse: true);
    } else {
      _breath.stop();
      _breath.value = 1;
    }
  }

  @override
  void dispose() {
    _breath.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Semantics(
          button: true,
          expanded: _open,
          label: _open ? 'Hide reasoning' : 'Show reasoning',
          child: InkWell(
            onTap: () => setState(() => _open = !_open),
            borderRadius: BorderRadius.circular(CortexRadius.md),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: CortexSize.touchTarget),
              child: Row(
                children: <Widget>[
                  _Breath(animation: _breath, live: widget.live),
                  const SizedBox(width: CortexSpace.md),
                  Expanded(
                    child: Text(
                      widget.live ? 'Reasoning…' : 'Reasoning',
                      style: context.cortexText.labelMedium?.copyWith(
                        color: colors.textSecondary,
                      ),
                    ),
                  ),
                  AnimatedRotation(
                    turns: _open ? 0.5 : 0,
                    duration: CortexMotion.fast,
                    curve: CortexMotion.standard,
                    child: Icon(
                      Icons.expand_more,
                      size: CortexSpace.xl,
                      color: colors.textMuted,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
        AnimatedSize(
          duration: CortexMotion.normal,
          curve: CortexMotion.standard,
          alignment: Alignment.topCenter,
          child: _open
              ? Padding(
                  padding: const EdgeInsets.only(top: CortexSpace.sm),
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: colors.surface,
                      borderRadius: BorderRadius.circular(CortexRadius.md),
                      border: Border.all(color: colors.outline, width: CortexSize.hairline),
                    ),
                    child: Padding(
                      padding: const EdgeInsets.all(CortexSpace.md),
                      child: SelectableText(
                        widget.reasoning,
                        style: context.cortexText.bodySmall?.copyWith(
                          color: colors.textSecondary,
                          fontStyle: FontStyle.italic,
                        ),
                      ),
                    ),
                  ),
                )
              : const SizedBox(width: double.infinity, height: CortexSpace.none),
        ),
      ],
    );
  }
}

/// The small dot that marks the row: accent while reasoning arrives, a quiet
/// outline once it has settled.
class _Breath extends StatelessWidget {
  const _Breath({required this.animation, required this.live});

  final Animation<double> animation;
  final bool live;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final dot = Container(
      width: CortexSize.dot,
      height: CortexSize.dot,
      decoration: BoxDecoration(
        color: live ? colors.accent : colors.textMuted,
        shape: BoxShape.circle,
      ),
    );
    if (!live) return dot;
    return FadeTransition(
      opacity: animation.drive(
        Tween<double>(begin: CortexMotion.breathMinOpacity, end: 1),
      ),
      child: dot,
    );
  }
}
