/// The mascot is the presence: four states, one slow breath, and a semantics
/// label a screen reader can announce.
library;

import 'package:flutter/material.dart';

import 'theme.dart';
import 'tokens.dart';

/// What the agent is doing, as far as the mascot is concerned.
enum MascotState {
  idle,
  thinking,
  acting,
  error;

  /// The words a screen reader announces for this state.
  String get semanticsLabel => switch (this) {
        MascotState.idle => 'Cortex is idle',
        MascotState.thinking => 'Cortex is thinking',
        MascotState.acting => 'Cortex is using a tool',
        MascotState.error => 'Cortex hit an error',
      };

  /// The image asset that carries the state. Idle and acting share the resting
  /// pose; acting is told apart by the accent ring around it.
  String get asset => switch (this) {
        MascotState.idle || MascotState.acting => 'assets/cortex-mascot.png',
        MascotState.thinking || MascotState.error => 'assets/cortex-mascot-thinking.png',
      };

  /// The ring colour: the state's own signal, around the same mascot.
  Color ringColor(CortexColors colors) => switch (this) {
        MascotState.idle => colors.outline,
        MascotState.thinking => colors.accent,
        MascotState.acting => colors.success,
        MascotState.error => colors.danger,
      };

  /// Whether the breath runs: a failure holds still, so the answer is the
  /// error text and not a moving picture.
  bool get breathes => this != MascotState.error;
}

/// [Mascot]'s size variants.
enum MascotSize {
  inline(CortexSize.mascotInline),
  card(CortexSize.mascotCard),
  hero(CortexSize.mascotHero);

  const MascotSize(this.diameter);

  final double diameter;
}

/// The mascot with its breathing animation and state ring.
///
/// It never triggers haptics itself: the caller that owns the system haptics
/// setting does, on [onStateChanged]. Breathing is skipped when the platform
/// asks for reduced motion.
class Mascot extends StatefulWidget {
  const Mascot({
    required this.state,
    this.size = MascotSize.card,
    this.onStateChanged,
    super.key,
  });

  final MascotState state;
  final MascotSize size;
  final ValueChanged<MascotState>? onStateChanged;

  @override
  State<Mascot> createState() => _MascotState();
}

class _MascotState extends State<Mascot> with SingleTickerProviderStateMixin {
  late final AnimationController _breath = AnimationController(
    vsync: this,
    duration: CortexMotion.breath,
  );

  @override
  void initState() {
    super.initState();
    if (widget.state.breathes) _breath.repeat(reverse: true);
  }

  @override
  void didUpdateWidget(Mascot oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.state == widget.state) return;
    if (widget.state.breathes) {
      if (!_breath.isAnimating) _breath.repeat(reverse: true);
    } else {
      _breath.stop();
      _breath.value = _breath.lowerBound;
    }
    widget.onStateChanged?.call(widget.state);
  }

  @override
  void dispose() {
    _breath.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final reduceMotion = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final ring = widget.state.ringColor(colors);

    final image = Semantics(
      label: widget.state.semanticsLabel,
      image: true,
      child: ExcludeSemantics(
        child: Image.asset(
          widget.state.asset,
          width: widget.size.diameter,
          height: widget.size.diameter,
          fit: BoxFit.contain,
          filterQuality: FilterQuality.medium,
          gaplessPlayback: true,
        ),
      ),
    );

    return Container(
      width: widget.size.diameter,
      height: widget.size.diameter,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        border: Border.all(color: ring, width: CortexSize.hairline),
        color: colors.surface,
      ),
      padding: const EdgeInsets.all(CortexSpace.xs),
      child: reduceMotion
          ? image
          : AnimatedBuilder(
              animation: _breath,
              builder: (context, child) {
                final t = CortexMotion.breathCurve.transform(_breath.value);
                final scale = 1 + (t * 0.03);
                return Transform.scale(
                  scale: scale,
                  child: Opacity(opacity: 0.92 + (t * 0.08), child: child),
                );
              },
              child: image,
            ),
    );
  }
}
