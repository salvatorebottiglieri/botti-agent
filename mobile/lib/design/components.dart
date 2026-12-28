/// Composite design-system pieces shared by screens: cards, empty states,
/// banners, chips and the streaming caret.
library;

import 'package:flutter/material.dart';

import 'mascot.dart';
import 'theme.dart';
import 'tokens.dart';

/// A resting surface. [raised] marks a card that must not be mistaken for
/// conversation text — the frozen consent card, a selected goal.
class CortexCard extends StatelessWidget {
  const CortexCard({
    required this.child,
    this.raised = false,
    this.padding = const EdgeInsets.all(CortexSpace.lg),
    this.accent,
    super.key,
  });

  final Widget child;
  final bool raised;
  final EdgeInsetsGeometry padding;

  /// Replaces the hairline with a state colour (a failure, a pending answer).
  final Color? accent;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: raised ? colors.surfaceRaised : colors.surface,
        borderRadius: BorderRadius.circular(CortexRadius.lg),
        border: Border.all(
          color: accent ?? colors.outline,
          width: CortexSize.hairline,
        ),
        boxShadow: raised ? CortexElevation.low : CortexElevation.none,
      ),
      child: Padding(padding: padding, child: child),
    );
  }
}

/// Fade-and-slide a part in, once: the animation runs when the widget is first
/// inserted and never again, so a streamed update cannot re-run it.
class CortexEnterOnce extends StatefulWidget {
  const CortexEnterOnce({required this.child, this.from = 0.94, super.key});

  final Widget child;

  /// The scale the part starts at (1.0 is no scale animation).
  final double from;

  @override
  State<CortexEnterOnce> createState() => _CortexEnterOnceState();
}

class _CortexEnterOnceState extends State<CortexEnterOnce>
    with SingleTickerProviderStateMixin {
  late final AnimationController _controller = AnimationController(
    vsync: this,
    duration: CortexMotion.normal,
  )..forward();

  late final Animation<double> _curve = CurvedAnimation(
    parent: _controller,
    curve: CortexMotion.entrance,
  );

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FadeTransition(
      opacity: CurvedAnimation(parent: _controller, curve: CortexMotion.standard),
      child: ScaleTransition(
        scale: Tween<double>(begin: widget.from, end: 1).animate(_curve),
        alignment: Alignment.centerLeft,
        child: widget.child,
      ),
    );
  }
}

/// A small uppercase label that names a block ("TOOLS", "STEPS").
class CortexSectionLabel extends StatelessWidget {
  const CortexSectionLabel(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return Text(
      text.toUpperCase(),
      style: context.cortexText.labelSmall?.copyWith(
        color: colors.textMuted,
        letterSpacing: 0.8,
      ),
    );
  }
}

/// A coloured dot plus a word. The dot never carries meaning alone.
class StatusDot extends StatelessWidget {
  const StatusDot({required this.color, required this.label, super.key});

  final Color color;
  final String label;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      label: label,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final text = Text(label, style: context.cortexText.labelMedium);
          return Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: CortexSize.dot,
                height: CortexSize.dot,
                decoration: BoxDecoration(color: color, shape: BoxShape.circle),
              ),
              const SizedBox(width: CortexSpace.sm),
              // Wrap a long label when the parent bounds the row; stay loose
              // when an unconstrained Row leaves the width unbounded.
              if (constraints.hasBoundedWidth) Flexible(child: text) else text,
            ],
          );
        },
      ),
    );
  }
}

/// The accent caret that follows the last character of a streamed text run.
class StreamingCaret extends StatefulWidget {
  const StreamingCaret({this.active = true, super.key});

  final bool active;

  @override
  State<StreamingCaret> createState() => _StreamingCaretState();
}

class _StreamingCaretState extends State<StreamingCaret> with SingleTickerProviderStateMixin {
  late final AnimationController _blink = AnimationController(
    vsync: this,
    duration: CortexMotion.caretBlink,
  );

  @override
  void initState() {
    super.initState();
    if (widget.active) _blink.repeat(reverse: true);
  }

  @override
  void didUpdateWidget(StreamingCaret oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.active == widget.active) return;
    if (widget.active) {
      _blink.repeat(reverse: true);
    } else {
      _blink.stop();
    }
  }

  @override
  void dispose() {
    _blink.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.active) return const SizedBox.shrink();
    final colors = context.cortex;
    return AnimatedBuilder(
      animation: _blink,
      builder: (context, _) => Opacity(
        opacity: 0.25 + (0.75 * _blink.value),
        child: Container(
          width: CortexSize.caretWidth,
          height: CortexSize.caretHeight,
          margin: const EdgeInsets.only(left: CortexSpace.xxs),
          decoration: BoxDecoration(
            color: colors.accent,
            borderRadius: BorderRadius.circular(CortexRadius.sm),
          ),
        ),
      ),
    );
  }
}

/// An empty state: the mascot, one sentence of voice, and the next action.
class CortexEmptyState extends StatelessWidget {
  const CortexEmptyState({
    required this.title,
    required this.body,
    this.mascotState = MascotState.idle,
    this.actionLabel,
    this.onAction,
    super.key,
  });

  final String title;
  final String body;
  final MascotState mascotState;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(CortexSpace.xl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Mascot(state: mascotState, size: MascotSize.card),
            const SizedBox(height: CortexSpace.lg),
            Text(
              title,
              textAlign: TextAlign.center,
              style: context.cortexText.titleMedium,
            ),
            const SizedBox(height: CortexSpace.sm),
            Text(
              body,
              textAlign: TextAlign.center,
              style: context.cortexText.bodyMedium?.copyWith(color: colors.textSecondary),
            ),
            if (actionLabel != null && onAction != null) ...[
              const SizedBox(height: CortexSpace.lg),
              FilledButton(onPressed: onAction, child: Text(actionLabel!)),
            ],
          ],
        ),
      ),
    );
  }
}

/// The tone of a [CortexBanner].
enum BannerTone { info, warning, danger }

/// A persistent strip above the content, with one explicit action. Used for
/// the dropped connection: the turn is kept, and the reconnect is a tap.
class CortexBanner extends StatelessWidget {
  const CortexBanner({
    required this.message,
    this.actionLabel,
    this.onAction,
    this.tone = BannerTone.warning,
    this.loading = false,
    super.key,
  });

  final String message;
  final String? actionLabel;
  final VoidCallback? onAction;
  final BannerTone tone;

  /// Shows a spinner instead of the offline icon (the resuming state).
  final bool loading;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final accent = switch (tone) {
      BannerTone.info => colors.accent,
      BannerTone.warning => colors.warning,
      BannerTone.danger => colors.danger,
    };
    return Semantics(
      liveRegion: true,
      child: Container(
        margin: const EdgeInsets.symmetric(
          horizontal: CortexSpace.pageGutter,
          vertical: CortexSpace.sm,
        ),
        padding: const EdgeInsets.symmetric(
          horizontal: CortexSpace.lg,
          vertical: CortexSpace.md,
        ),
        decoration: BoxDecoration(
          color: colors.surfaceRaised,
          borderRadius: BorderRadius.circular(CortexRadius.md),
          border: Border.all(color: accent, width: CortexSize.hairline),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (loading)
              SizedBox(
                width: CortexSpace.lg,
                height: CortexSpace.lg,
                child: CircularProgressIndicator(
                  strokeWidth: CortexSize.caretWidth,
                  color: accent,
                ),
              )
            else
              Icon(Icons.cloud_off_outlined, color: accent, size: CortexSpace.xl),
            const SizedBox(width: CortexSpace.md),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(message, style: context.cortexText.bodyMedium),
                  if (actionLabel != null && onAction != null) ...[
                    const SizedBox(height: CortexSpace.xs),
                    ConstrainedBox(
                      constraints: const BoxConstraints(
                        minHeight: CortexSize.touchTarget,
                      ),
                      child: SizedBox(
                        width: double.infinity,
                        child: TextButton(
                          onPressed: onAction,
                          child: Text(actionLabel!),
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// A tappable answer: the option label is the message that gets sent, so the
/// chip's text is the contract, never a prettified alias.
class CortexChip extends StatelessWidget {
  const CortexChip({
    required this.label,
    this.onPressed,
    this.icon,
    this.closesLine = false,
    super.key,
  });

  final String label;
  final VoidCallback? onPressed;
  final IconData? icon;
  final bool closesLine;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final enabled = onPressed != null;
    return ConstrainedBox(
      constraints: const BoxConstraints(minHeight: CortexSize.touchTarget),
      child: Padding(
        padding: EdgeInsets.only(right: closesLine ? CortexSpace.none : CortexSpace.sm),
        child: ActionChip(
          onPressed: onPressed,
          label: Text(label),
          avatar: icon == null ? null : Icon(icon, size: CortexSpace.lg),
          labelStyle: context.cortexText.labelLarge?.copyWith(
            color: enabled ? colors.textPrimary : colors.textMuted,
          ),
          side: BorderSide(
            color: enabled ? colors.accent : colors.outline,
            width: CortexSize.hairline,
          ),
          backgroundColor: colors.surfaceRaised,
          elevation: 0,
          pressElevation: 0,
        ),
      ),
    );
  }
}
