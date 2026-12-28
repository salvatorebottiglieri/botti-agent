/// The app-level share drain: asks the platform once at start and again every
/// time the app comes back to the foreground.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../state/share.dart';

/// Wraps the app's home so a share is drained at start and on resume,
/// whichever screen (pairing or the shell) is showing.
class ShareIntake extends ConsumerStatefulWidget {
  const ShareIntake({required this.child, super.key});

  final Widget child;

  @override
  ConsumerState<ShareIntake> createState() => _ShareIntakeState();
}

class _ShareIntakeState extends ConsumerState<ShareIntake>
    with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _drain();
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    _drain();
  }

  void _drain() {
    if (!mounted) return;
    unawaited(ref.read(pendingShareProvider.notifier).drain());
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
