/// First launch: the address, the token, a connection test, and the save.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/cortex_api.dart';
import '../api/models.dart';
import '../../design/components.dart';
import '../../design/mascot.dart';
import '../../design/theme.dart';
import '../../design/tokens.dart';
import '../storage/pairing_store.dart';
import '../state/providers.dart';
import '../state/share.dart';
import 'status_screen.dart';

/// Pair with one Cortex: the base URL in preferences, the token in the
/// keystore, after a `/health` check that shows every component.
class PairingScreen extends ConsumerStatefulWidget {
  const PairingScreen({super.key});

  @override
  ConsumerState<PairingScreen> createState() => _PairingScreenState();
}

class _PairingScreenState extends ConsumerState<PairingScreen> {
  final TextEditingController _url = TextEditingController();
  final TextEditingController _token = TextEditingController();

  bool _testing = false;
  bool _saving = false;
  String? _error;
  Health? _health;

  @override
  void dispose() {
    _url.dispose();
    _token.dispose();
    super.dispose();
  }

  Future<void> _test() async {
    final urlError = Pairing.validateUrl(_url.text);
    if (urlError != null) {
      setState(() => _error = urlError);
      return;
    }
    final tokenError = Pairing.validateToken(_token.text);
    if (tokenError != null) {
      setState(() => _error = tokenError);
      return;
    }
    setState(() {
      _testing = true;
      _error = null;
      _health = null;
    });
    try {
      final health = await ref.read(connectionTesterProvider)(
        Pairing.normalizeUrl(_url.text),
        _token.text.trim(),
      );
      if (!mounted) return;
      setState(() {
        _testing = false;
        _health = health;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _testing = false;
        _error = e is CortexApiException ? e.message : '$e';
      });
    }
  }

  Future<void> _save() async {
    final urlError = Pairing.validateUrl(_url.text);
    if (urlError != null) {
      setState(() => _error = urlError);
      return;
    }
    final tokenError = Pairing.validateToken(_token.text);
    if (tokenError != null) {
      setState(() => _error = tokenError);
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    await ref.read(pairingProvider.notifier).save(
          Pairing(
            baseUrl: Pairing.normalizeUrl(_url.text),
            token: _token.text.trim(),
          ),
        );
    if (!mounted) return;
    setState(() => _saving = false);
  }

  /// The waiting notice while a share is pending; the screen only watches it.
  Widget? _waitingNotice() {
    if (ref.watch(pendingShareProvider) == null) return null;
    return const CortexBanner(
      message:
          'The text you shared is waiting. Pair Cortex and it lands in your composer.',
      tone: BannerTone.info,
    );
  }

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final notice = _waitingNotice();
    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(CortexSpace.pageGutter),
          children: [
            ?notice,
            if (notice != null) const SizedBox(height: CortexSpace.lg),
            const SizedBox(height: CortexSpace.xl),
            const Center(child: Mascot(state: MascotState.idle, size: MascotSize.hero)),
            const SizedBox(height: CortexSpace.lg),
            Text('Cortex', style: context.cortexText.displaySmall, textAlign: TextAlign.center),
            const SizedBox(height: CortexSpace.sm),
            Text(
              'Your agent runs on your own machine. Point the phone at it once.',
              textAlign: TextAlign.center,
              style: context.cortexText.bodyMedium,
            ),
            const SizedBox(height: CortexSpace.xl),
            TextField(
              controller: _url,
              keyboardType: TextInputType.url,
              autocorrect: false,
              decoration: const InputDecoration(
                labelText: 'Base URL',
                hintText: 'http://192.168.1.10:8000',
              ),
            ),
            const SizedBox(height: CortexSpace.md),
            TextField(
              controller: _token,
              autocorrect: false,
              enableSuggestions: false,
              obscureText: true,
              decoration: const InputDecoration(
                labelText: 'Token',
                hintText: 'ctx_…',
                helperText: 'Printed by `cortex token:create`. Stored in the device keystore.',
              ),
            ),
            const SizedBox(height: CortexSpace.lg),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    onPressed: _testing ? null : _test,
                    child: _testing
                        ? const SizedBox(
                            width: CortexSpace.lg,
                            height: CortexSpace.lg,
                            child: CircularProgressIndicator(strokeWidth: CortexSize.caretWidth),
                          )
                        : const Text('Test connection'),
                  ),
                ),
                const SizedBox(width: CortexSpace.sm),
                Expanded(
                  child: FilledButton(
                    onPressed: _saving ? null : _save,
                    child: _saving
                        ? const SizedBox(
                            width: CortexSpace.lg,
                            height: CortexSpace.lg,
                            child: CircularProgressIndicator(strokeWidth: CortexSize.caretWidth),
                          )
                        : const Text('Pair'),
                  ),
                ),
              ],
            ),
            if (_error != null) ...[
              const SizedBox(height: CortexSpace.md),
              Text(
                _error!,
                style: context.cortexText.bodyMedium?.copyWith(color: colors.danger),
              ),
            ],
            if (_health != null) ...[
              const SizedBox(height: CortexSpace.lg),
              Row(
                children: [
                  StatusDot(
                    color: _health!.isHealthy ? colors.success : colors.warning,
                    label: _health!.isHealthy ? 'reachable' : 'reachable, unhealthy',
                  ),
                  const Spacer(),
                  Text(
                    'version ${_health!.version}',
                    style: context.cortexText.labelSmall,
                  ),
                ],
              ),
              const SizedBox(height: CortexSpace.sm),
              for (final component in _health!.components.values)
                Padding(
                  padding: const EdgeInsets.only(bottom: CortexSpace.sm),
                  child: ComponentRow(
                    component: component,
                    roundTrip: _health!.roundTrip,
                  ),
                ),
              Text(
                'Saved after pairing; you can re-check it in Status.',
                style: context.cortexText.bodySmall,
              ),
            ],
          ],
        ),
      ),
    );
  }
}
