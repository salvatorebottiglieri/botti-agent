/// Goals: the list, the create sheet, and one goal watched while it runs.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/cortex_api.dart';
import '../api/models.dart';
import '../../design/components.dart';
import '../../design/mascot.dart';
import '../../design/theme.dart';
import '../../design/tokens.dart';
import '../state/providers.dart';
import 'format.dart';

/// Active goals with their status, and a way to start one.
class GoalsScreen extends ConsumerWidget {
  const GoalsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final goals = ref.watch(goalsProvider);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Goals'),
        actions: [
          IconButton(
            tooltip: 'Refresh goals',
            icon: const Icon(Icons.refresh),
            onPressed: () => ref.read(goalsProvider.notifier).refresh(),
          ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _NewGoalSheet.show(context),
        icon: const Icon(Icons.add),
        label: const Text('New goal'),
        backgroundColor: context.cortex.accent,
        foregroundColor: context.cortex.onAccent,
      ),
      body: SafeArea(child: _body(context, ref, goals)),
    );
  }

  Widget _body(
    BuildContext context,
    WidgetRef ref,
    AsyncValue<List<Goal>> goals,
  ) {
    if (goals.isLoading && !goals.hasValue) {
      return const Center(child: CircularProgressIndicator());
    }
    if (goals.hasError && !goals.hasValue) {
      final error = goals.error;
      return CortexEmptyState(
        mascotState: MascotState.error,
        title: 'The goal list did not load',
        body: error is CortexApiException ? error.message : '$error',
        actionLabel: 'Try again',
        onAction: () => ref.read(goalsProvider.notifier).refresh(),
      );
    }
    final rows = goals.value ?? const <Goal>[];
    if (rows.isEmpty) {
      return CortexEmptyState(
        mascotState: MascotState.idle,
        title: 'No goals running',
        body:
            'A goal is a task the agent works on in the background. Start one and '
            'watch its steps land here.',
        actionLabel: 'Create a goal',
        onAction: () => _NewGoalSheet.show(context),
      );
    }
    return RefreshIndicator(
      onRefresh: () => ref.read(goalsProvider.notifier).refresh(),
      child: ListView.separated(
        padding: const EdgeInsets.fromLTRB(
          CortexSpace.pageGutter,
          CortexSpace.md,
          CortexSpace.pageGutter,
          CortexSpace.xxxl,
        ),
        itemCount: rows.length,
        separatorBuilder: (_, _) => const SizedBox(height: CortexSpace.sm),
        itemBuilder: (context, index) => GoalTile(goal: rows[index]),
      ),
    );
  }
}

/// One goal: its description, status and how many steps it has taken.
class GoalTile extends StatelessWidget {
  const GoalTile({required this.goal, super.key});

  final Goal goal;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return Semantics(
      button: true,
      label:
          'Goal ${goal.description}, ${goal.status}, ${goal.steps.length} steps',
      child: CortexCard(
        padding: const EdgeInsets.all(CortexSpace.lg),
        child: InkWell(
          onTap: () => Navigator.of(context).push(
            MaterialPageRoute<void>(
              builder: (_) => GoalDetailScreen(goalId: goal.id),
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  GoalStatusChip(goal: goal),
                  const Spacer(),
                  Text(
                    '${goal.steps.length} steps',
                    style: context.cortexText.labelSmall,
                  ),
                ],
              ),
              const SizedBox(height: CortexSpace.sm),
              Text(goal.description, style: context.cortexText.bodyLarge),
              if (goal.error != null) ...[
                const SizedBox(height: CortexSpace.xs),
                Text(
                  goal.error!,
                  style: context.cortexText.bodySmall?.copyWith(
                    color: colors.danger,
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// The goal's status, coloured by outcome.
class GoalStatusChip extends StatelessWidget {
  const GoalStatusChip({required this.goal, super.key});

  final Goal goal;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final color = switch (goal.status) {
      'completed' => colors.success,
      'failed' => colors.danger,
      'running' || 'in_progress' => colors.accent,
      'paused' => colors.warning,
      _ => colors.neutral,
    };
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: CortexSpace.md,
        vertical: CortexSpace.xxs,
      ),
      decoration: BoxDecoration(
        color: colors.surfaceRaised,
        borderRadius: BorderRadius.circular(CortexRadius.pill),
        border: Border.all(color: color, width: CortexSize.hairline),
      ),
      child: Text(
        goal.status,
        style: context.cortexText.labelSmall?.copyWith(color: color),
      ),
    );
  }
}

/// One goal, polled while it is open. No websocket: a screen someone is
/// watching is a 2 s poll away from being live.
class GoalDetailScreen extends ConsumerStatefulWidget {
  const GoalDetailScreen({required this.goalId, super.key});

  final String goalId;

  @override
  ConsumerState<GoalDetailScreen> createState() => _GoalDetailScreenState();
}

class _GoalDetailScreenState extends ConsumerState<GoalDetailScreen> {
  /// Captured once: `ref` is unsafe in `dispose`, and stopping the poll is the
  /// one thing this screen must do on the way out.
  late final GoalDetailController _controller = ref.read(goalDetailProvider.notifier);

  @override
  void initState() {
    super.initState();
    Future<void>.microtask(() => _controller.open(widget.goalId));
  }

  @override
  void dispose() {
    _controller.stop();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final detail = ref.watch(goalDetailProvider);
    final goal = detail.goal;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Goal'),
        actions: [
          IconButton(
            tooltip: 'Refresh goal',
            icon: const Icon(Icons.refresh),
            onPressed: () =>
                ref.read(goalDetailProvider.notifier).refresh(widget.goalId),
          ),
        ],
      ),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: () =>
              ref.read(goalDetailProvider.notifier).refresh(widget.goalId),
          child: ListView(
            padding: const EdgeInsets.all(CortexSpace.pageGutter),
            children: [
              if (goal == null)
                Padding(
                  padding: const EdgeInsets.symmetric(
                    vertical: CortexSpace.xxl,
                  ),
                  child: Center(
                    child: detail.loading
                        ? const CircularProgressIndicator()
                        : Text(detail.error ?? 'Goal not found'),
                  ),
                )
              else ...[
                Row(
                  children: [
                    GoalStatusChip(goal: goal),
                    const SizedBox(width: CortexSpace.md),
                    if (detail.polling)
                      Text('watching…', style: context.cortexText.labelSmall),
                  ],
                ),
                const SizedBox(height: CortexSpace.sm),
                Text(goal.description, style: context.cortexText.titleMedium),
                if (goal.resultMessage != null) ...[
                  const SizedBox(height: CortexSpace.sm),
                  Text(
                    goal.resultMessage!,
                    style: context.cortexText.bodyMedium,
                  ),
                ],
                if (goal.error != null) ...[
                  const SizedBox(height: CortexSpace.sm),
                  Text(
                    goal.error!,
                    style: context.cortexText.bodyMedium?.copyWith(
                      color: context.cortex.danger,
                    ),
                  ),
                ],
                const SizedBox(height: CortexSpace.xl),
                const CortexSectionLabel('Steps'),
                const SizedBox(height: CortexSpace.sm),
                if (goal.steps.isEmpty)
                  Text(
                    'No steps yet. The first one appears when the agent acts.',
                    style: context.cortexText.bodySmall,
                  ),
                for (final step in goal.steps) GoalStepRow(step: step),
                if (goal.iterations != null) ...[
                  const SizedBox(height: CortexSpace.md),
                  Text(
                    '${goal.iterations} iterations',
                    style: context.cortexText.labelSmall,
                  ),
                ],
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// One goal step, with its result or its error.
class GoalStepRow extends StatelessWidget {
  const GoalStepRow({required this.step, super.key});

  final GoalStep step;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return Padding(
      padding: const EdgeInsets.only(bottom: CortexSpace.md),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            step.failed ? Icons.close_rounded : Icons.check_rounded,
            color: step.failed ? colors.danger : colors.success,
            size: CortexSpace.lg,
          ),
          const SizedBox(width: CortexSpace.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${step.stepNumber}. ${step.action}',
                  style: context.cortexText.labelLarge,
                ),
                if (step.result != null)
                  Text(
                    firstLine(step.result),
                    style: context.cortexText.bodySmall,
                  ),
                if (step.error != null)
                  Text(
                    step.error!,
                    style: context.cortexText.bodySmall?.copyWith(
                      color: colors.danger,
                    ),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// The create sheet: a description and a priority, nothing else.
class _NewGoalSheet extends ConsumerStatefulWidget {
  static Future<void> show(BuildContext context) {
    return showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: context.cortex.surface,
      builder: (_) => const _NewGoalSheet(),
    );
  }

  const _NewGoalSheet();

  @override
  ConsumerState<_NewGoalSheet> createState() => _NewGoalSheetState();
}

class _NewGoalSheetState extends ConsumerState<_NewGoalSheet> {
  final TextEditingController _description = TextEditingController();
  String _priority = 'normal';
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _description.dispose();
    super.dispose();
  }

  Future<void> _create() async {
    final text = _description.text.trim();
    if (text.isEmpty) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await ref
          .read(goalsProvider.notifier)
          .create(description: text, priority: _priority);
      if (!mounted) return;
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = e is CortexApiException ? e.message : '$e';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return ConstrainedBox(
      constraints: BoxConstraints(
        maxHeight:
            MediaQuery.sizeOf(context).height *
            CortexSize.sheetMaxHeightFraction,
      ),
      child: SingleChildScrollView(
        padding: EdgeInsets.only(
          left: CortexSpace.pageGutter,
          right: CortexSpace.pageGutter,
          top: CortexSpace.lg,
          bottom:
              MediaQuery.viewInsetsOf(context).bottom + CortexSpace.pageGutter,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('New goal', style: context.cortexText.titleMedium),
            const SizedBox(height: CortexSpace.sm),
            Text(
              'The agent runs it in the background and records every step.',
              style: context.cortexText.bodySmall,
            ),
            const SizedBox(height: CortexSpace.md),
            TextField(
              controller: _description,
              autofocus: true,
              minLines: 2,
              maxLines: 4,
              maxLength: 500,
              decoration: const InputDecoration(
                hintText: 'What should Cortex do?',
              ),
            ),
            const SizedBox(height: CortexSpace.sm),
            Wrap(
              spacing: CortexSpace.sm,
              children: [
                for (final priority in const <String>['low', 'normal', 'high'])
                  ChoiceChip(
                    label: Text(priority),
                    selected: _priority == priority,
                    onSelected: (_) => setState(() => _priority = priority),
                  ),
              ],
            ),
            if (_error != null) ...[
              const SizedBox(height: CortexSpace.sm),
              Text(
                _error!,
                style: context.cortexText.bodySmall?.copyWith(
                  color: colors.danger,
                ),
              ),
            ],
            const SizedBox(height: CortexSpace.md),
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                TextButton(
                  onPressed: _saving ? null : () => Navigator.of(context).pop(),
                  child: const Text('Cancel'),
                ),
                const SizedBox(width: CortexSpace.sm),
                FilledButton(
                  onPressed: _saving ? null : _create,
                  child: _saving
                      ? const SizedBox(
                          width: CortexSpace.lg,
                          height: CortexSpace.lg,
                          child: CircularProgressIndicator(
                            strokeWidth: CortexSize.caretWidth,
                          ),
                        )
                      : const Text('Start it'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
