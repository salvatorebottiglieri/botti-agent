/// The chat screen: a session's turns, the composer, and the session actions.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../design/components.dart';
import '../../../design/mascot.dart';
import '../../../design/theme.dart';
import '../../../design/tokens.dart';
import '../../state/chat_controller.dart';
import '../../state/chat_state.dart';
import '../../state/share.dart';
import '../../state/tabs.dart';
import '../../state/voice_controller.dart';
import '../format.dart';
import '../presence_mascot.dart';
import 'parts.dart';
import 'turn_view.dart';

/// The screen one turn of the loop plays on.
class ChatScreen extends ConsumerStatefulWidget {
  const ChatScreen({super.key});

  @override
  ConsumerState<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends ConsumerState<ChatScreen> {
  final TextEditingController _composer = TextEditingController();
  final ScrollController _scroll = ScrollController();
  ProviderSubscription<String?>? _shareSubscription;
  VoiceController? _voiceController;
  int _appliedVoiceRevision = -1;
  bool _applyingVoiceEdit = false;

  /// Whether the list follows new text. Cleared when the user scrolls up, so a
  /// streamed delta never yanks the conversation out from under a reader.
  bool _follow = true;

  @override
  void initState() {
    super.initState();
    _scroll.addListener(_onScroll);
    _composer.addListener(_onComposerChanged);
    _voiceController = ref.read(voiceProvider.notifier);
    // A share that arrives while Chat is alive; an already-pending one is
    // picked up by the post-frame consume below.
    _shareSubscription = ref.listenManual<String?>(pendingShareProvider,
        (_, next) {
      if (next != null) _consumeShare();
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _consumeShare();
    });
  }

  @override
  void dispose() {
    _composer.removeListener(_onComposerChanged);
    try {
      final voice = _voiceController;
      if (voice != null) {
        // Riverpod forbids state changes during dispose; run on the microtask
        // queue once the widget tree finishes unmounting.
        scheduleMicrotask(() {
          unawaited(voice.cancelDictation());
          unawaited(voice.stopReadAloud());
        });
      }
    } catch (_) {
      // The provider scope may already be tearing down.
    }
    _shareSubscription?.close();
    _scroll.removeListener(_onScroll);
    _scroll.dispose();
    _composer.dispose();
    super.dispose();
  }

  /// A manual edit stops dictation and keeps what the user typed.
  void _onComposerChanged() {
    if (_applyingVoiceEdit || !mounted) return;
    final voice = ref.read(voiceProvider);
    if (voice.listening) {
      unawaited(
        ref
            .read(voiceProvider.notifier)
            .cancelDictation(keepEditedField: true),
      );
    }
  }

  void _applyVoiceEdit(ComposerEdit? edit) {
    if (edit == null || edit.revision <= _appliedVoiceRevision) return;
    _appliedVoiceRevision = edit.revision;
    _applyingVoiceEdit = true;
    try {
      _composer.value = TextEditingValue(
        text: edit.text,
        selection: TextSelection.collapsed(offset: edit.text.length),
      );
    } finally {
      _applyingVoiceEdit = false;
    }
  }

  void _onChatChanged(ChatState? previous, ChatState next) {
    final previousLength = previous?.turns.length ?? 0;
    final reset = previous == null ||
        next.turns.length != previousLength ||
        next.sessionId != previous.sessionId ||
        next.historyLoading;
    if (!reset) return;
    try {
      final voice = ref.read(voiceProvider.notifier);
      unawaited(voice.stopReadAloud());
      final cleared = next.historyLoading ||
          (next.turns.isEmpty &&
              (next.sessionId == null ||
                  next.sessionId != previous?.sessionId));
      if (cleared) unawaited(voice.cancelDictation());
    } catch (_) {
      // The screen may be tearing down alongside the provider scope.
    }
  }

  /// Take the pending share, if any: null leaves the composer untouched.
  void _consumeShare() {
    final text = ref.read(pendingShareProvider.notifier).take();
    if (text == null) return;
    _applySharedText(text);
  }

  /// Put the shared text in the composer, replacing any draft, without sending
  /// or taking focus. An ended or idle conversation gives way to a fresh one.
  void _applySharedText(String text) {
    final chat = ref.read(chatProvider);
    if (chat.ended || chat.sessionState == 'idle') {
      ref.read(chatProvider.notifier).clear();
    }
    _composer.value = TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(offset: text.length),
    );
    ref.read(tabProvider.notifier).select(HomeTab.chat);
  }

  void _onScroll() {
    if (!_scroll.hasClients) return;
    final distance = _scroll.position.maxScrollExtent - _scroll.position.pixels;
    _follow = distance <= CortexSize.scrollFollowSlop;
  }

  void _followIfNeeded() {
    if (!_follow || !_scroll.hasClients) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scroll.hasClients) return;
      _scroll.animateTo(
        _scroll.position.maxScrollExtent,
        duration: CortexMotion.slow,
        curve: CortexMotion.standard,
      );
    });
  }

  Future<void> _send() async {
    final text = _composer.text.trim();
    if (text.isEmpty) return;
    final voice = ref.read(voiceProvider.notifier);
    await voice.stopDictation();
    await voice.cancelDictation(keepEditedField: true);
    await voice.stopReadAloud();
    if (!mounted) return;
    _composer.clear();
    _follow = true;
    await ref.read(chatProvider.notifier).send(text);
  }

  @override
  Widget build(BuildContext context) {
    final chat = ref.watch(chatProvider);
    final voice = ref.watch(voiceProvider);
    _voiceController = ref.read(voiceProvider.notifier);
    ref.listen<ChatState>(chatProvider, (previous, next) {
      _followIfNeeded();
      _onChatChanged(previous, next);
    });
    ref.listen<VoiceState>(voiceProvider, (_, next) {
      _applyVoiceEdit(next.composerEdit);
    });

    return Scaffold(
      appBar: AppBar(
        titleSpacing: CortexSpace.xs,
        title: Row(
          children: [
            const PresenceMascot(),
            const SizedBox(width: CortexSpace.md),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Cortex',
                    style: context.cortexText.titleMedium,
                    overflow: TextOverflow.ellipsis,
                  ),
                  if (chat.sessionId != null)
                    Text(
                      chat.ended
                          ? 'session ended'
                          : chat.sessionState == 'idle'
                          ? 'session idle'
                          : 'session active',
                      style: context.cortexText.labelSmall,
                      overflow: TextOverflow.ellipsis,
                    ),
                ],
              ),
            ),
          ],
        ),
        actions: [
          PopupMenuButton<_SessionAction>(
            tooltip: 'Session actions',
            icon: const Icon(Icons.more_horiz),
            onSelected: (action) async {
              final voice = ref.read(voiceProvider.notifier);
              await voice.stopReadAloud();
              await voice.cancelDictation();
              final controller = ref.read(chatProvider.notifier);
              switch (action) {
                case _SessionAction.newSession:
                  await controller.startNewSession();
                case _SessionAction.end:
                  await controller.endSession();
                case _SessionAction.resume:
                  await controller.resumeSession();
                case _SessionAction.clear:
                  controller.clear();
              }
            },
            itemBuilder: (context) => const <PopupMenuEntry<_SessionAction>>[
              PopupMenuItem<_SessionAction>(
                value: _SessionAction.newSession,
                child: Text('New session'),
              ),
              PopupMenuItem<_SessionAction>(
                value: _SessionAction.resume,
                child: Text('Resume idle session'),
              ),
              PopupMenuItem<_SessionAction>(
                value: _SessionAction.end,
                child: Text('End session'),
              ),
              PopupMenuItem<_SessionAction>(
                value: _SessionAction.clear,
                child: Text('Close conversation'),
              ),
            ],
          ),
        ],
      ),
      body: SafeArea(
        child: Column(
          children: [
            Expanded(child: _conversation(chat, voice)),
            if (chat.ended)
              _EndedBar(
                onNewSession: () =>
                    ref.read(chatProvider.notifier).startNewSession(),
              )
            else if (chat.sessionState == 'idle')
              _IdleBar(
                onResume: () => ref.read(chatProvider.notifier).resumeSession(),
              )
            else
              _composerBar(chat, voice),
          ],
        ),
      ),
    );
  }

  List<Widget> _banners(ChatState chat, VoiceState voice) {
    final cachedAt = chat.cachedAt;
    return <Widget>[
      if (chat.unauthorized)
        CortexBanner(
          message:
              'Cortex rejected the token (HTTP 401). Pair again from Status. '
              'Saved history was kept.',
          tone: BannerTone.danger,
          actionLabel: 'Status',
          onAction: () => ref.read(tabProvider.notifier).select(HomeTab.status),
        )
      else if (chat.error != null)
        CortexBanner(
          message: chat.error!,
          tone: BannerTone.danger,
          actionLabel: 'Retry',
          onAction: () => ref.read(chatProvider.notifier).startNewSession(),
        ),
      if (chat.stale)
        CortexBanner(
          message: cachedAt == null
              ? 'Saved state. Live answers may be newer.'
              : 'Saved state · last synced ${formatClock(cachedAt)}. '
                    'Live answers may be newer.',
          tone: BannerTone.warning,
        ),
      if (chat.lastTurn?.status == TurnStatus.resuming)
        const CortexBanner(
          message: 'Resuming the turn — picking up where it stopped…',
          tone: BannerTone.info,
          loading: true,
        )
      else if (chat.lastTurn?.status == TurnStatus.disconnected)
        CortexBanner(
          message:
              'The connection dropped mid-turn. The turn is kept; reconnect to continue where it stopped.',
          tone: BannerTone.danger,
          actionLabel: 'Reconnect',
          onAction: ref.read(chatProvider.notifier).resumeTurn,
        ),
      if (voice.dictationNotice != null)
        CortexBanner(message: voice.dictationNotice!, tone: BannerTone.info),
      if (voice.readAloudNotice != null)
        CortexBanner(message: voice.readAloudNotice!, tone: BannerTone.info),
    ];
  }

  Widget _conversation(ChatState chat, VoiceState voice) {
    final banners = _banners(chat, voice);
    if (chat.historyLoading) {
      return _scrollWithBanners(
        banners,
        const Padding(
          padding: EdgeInsets.all(CortexSpace.xxl),
          child: Center(child: CircularProgressIndicator()),
        ),
      );
    }
    if (chat.turns.isEmpty && !chat.checkingConsent) {
      return _scrollWithBanners(
        banners,
        Padding(
          padding: const EdgeInsets.symmetric(vertical: CortexSpace.xl),
          child: CortexEmptyState(
            mascotState: chat.sessionId == null
                ? MascotState.idle
                : MascotState.thinking,
            title: chat.sessionId == null
                ? 'Nothing has happened yet'
                : 'An empty session',
            body: chat.sessionId == null
                ? 'Pairing is done. Send a message and the turn appears here as it runs: '
                      'thinking, the tools it calls, then its answer.'
                : 'This session has no messages. Write one below and the agent starts here.',
            actionLabel: chat.sessionId == null ? 'Start a session' : null,
            onAction: chat.sessionId == null
                ? () => ref.read(chatProvider.notifier).startNewSession()
                : null,
          ),
        ),
      );
    }
    return ListView.builder(
      controller: _scroll,
      padding: const EdgeInsets.symmetric(vertical: CortexSpace.sm),
      itemCount: banners.length + chat.turns.length + (chat.checkingConsent ? 1 : 0),
      itemBuilder: (context, index) {
        if (index < banners.length) return banners[index];
        final turnIndex = index - banners.length;
        if (turnIndex >= chat.turns.length) {
          // The pending-consent read is in flight: the loading card sits after
          // the turns, and no card with guessed options is drawn.
          return const Padding(
            padding: EdgeInsets.fromLTRB(
              CortexSpace.pageGutter,
              0,
              CortexSpace.pageGutter,
              CortexSpace.partGap,
            ),
            child: ConsentCheckingCard(),
          );
        }
        final turn = chat.turns[turnIndex];
        return Padding(
          padding: const EdgeInsets.symmetric(horizontal: CortexSpace.pageGutter),
          child: TurnView(key: ValueKey<String>(turn.id), turn: turn),
        );
      },
    );
  }

  Widget _scrollWithBanners(List<Widget> banners, Widget child) {
    return LayoutBuilder(
      builder: (context, constraints) => SingleChildScrollView(
        child: ConstrainedBox(
          constraints: BoxConstraints(minHeight: constraints.maxHeight),
          child: Column(
            children: <Widget>[
              ...banners,
              child,
            ],
          ),
        ),
      ),
    );
  }

  Widget _composerBar(ChatState chat, VoiceState voice) {
    final colors = context.cortex;
    final listening = voice.listening;
    return Container(
      padding: const EdgeInsets.fromLTRB(
        CortexSpace.pageGutter,
        CortexSpace.sm,
        CortexSpace.pageGutter,
        CortexSpace.sm,
      ),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border(
          top: BorderSide(color: colors.outline, width: CortexSize.hairline),
        ),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          Expanded(
            child: TextField(
              controller: _composer,
              minLines: 1,
              maxLines: 5,
              textInputAction: TextInputAction.send,
              onSubmitted: (_) => _send(),
              enabled: !chat.resuming,
              decoration: InputDecoration(
                hintText: chat.resuming ? 'Resuming…' : 'Message Cortex',
                isDense: true,
              ),
            ),
          ),
          const SizedBox(width: CortexSpace.sm),
          Semantics(
            container: true,
            button: true,
            label: listening ? 'Stop dictation' : 'Voice input',
            child: IconButton(
              onPressed: () {
                final notifier = ref.read(voiceProvider.notifier);
                if (listening) {
                  unawaited(notifier.stopDictation());
                } else {
                  unawaited(notifier.startDictation(_composer.text));
                }
              },
              tooltip: listening ? 'Stop dictation' : 'Voice input',
              icon: Icon(listening ? Icons.stop : Icons.mic),
              style: IconButton.styleFrom(
                minimumSize: const Size(
                  CortexSize.touchTarget,
                  CortexSize.touchTarget,
                ),
                foregroundColor: colors.textPrimary,
              ),
            ),
          ),
          const SizedBox(width: CortexSpace.xs),
          ValueListenableBuilder<TextEditingValue>(
            valueListenable: _composer,
            builder: (context, value, _) {
              final enabled = chat.canSend && value.text.trim().isNotEmpty;
              return Semantics(
                container: true,
                button: true,
                enabled: enabled,
                label: 'Send message',
                child: IconButton.filled(
                  onPressed: enabled ? _send : null,
                  tooltip: 'Send message',
                  icon: const Icon(Icons.arrow_upward),
                  style: IconButton.styleFrom(
                    minimumSize: const Size(
                      CortexSize.touchTarget,
                      CortexSize.touchTarget,
                    ),
                    backgroundColor: colors.accent,
                    foregroundColor: colors.onAccent,
                    disabledBackgroundColor: colors.surfaceRaised,
                    disabledForegroundColor: colors.textMuted,
                  ),
                ),
              );
            },
          ),
        ],
      ),
    );
  }
}

/// The two states the composer cannot be in, each with the one action that
/// leaves them — without leaving the screen.
class _EndedBar extends StatelessWidget {
  const _EndedBar({required this.onNewSession});

  final VoidCallback onNewSession;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(CortexSpace.pageGutter),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border(
          top: BorderSide(color: colors.outline, width: CortexSize.hairline),
        ),
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              'This session has ended.',
              style: context.cortexText.bodyMedium,
            ),
          ),
          FilledButton(
            onPressed: onNewSession,
            child: const Text('New session'),
          ),
        ],
      ),
    );
  }
}

class _IdleBar extends StatelessWidget {
  const _IdleBar({required this.onResume});

  final VoidCallback onResume;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(CortexSpace.pageGutter),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border(
          top: BorderSide(color: colors.outline, width: CortexSize.hairline),
        ),
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              'This session is idle.',
              style: context.cortexText.bodyMedium,
            ),
          ),
          FilledButton(onPressed: onResume, child: const Text('Resume')),
        ],
      ),
    );
  }
}

enum _SessionAction { newSession, end, resume, clear }
