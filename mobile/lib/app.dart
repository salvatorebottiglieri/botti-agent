/// The app widget: two themes from one set of tokens, and the one decision a
/// first launch makes — paired or not.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'design/mascot.dart';
import 'design/theme.dart';
import 'src/state/launch_controller.dart';
import 'src/state/providers.dart';
import 'src/state/tabs.dart';
import 'src/state/widget_presence.dart';
import 'src/ui/home_shell.dart';
import 'src/ui/pairing_screen.dart';
import 'src/ui/share_intake.dart';

// `main` may only import app, state and storage; the launch overlay style comes
// from the same design source through this export.
export 'design/theme.dart' show CortexTheme;

/// Cortex on a phone.
class CortexApp extends ConsumerWidget {
  const CortexApp({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final pairing = ref.watch(pairingProvider);
    final mode = ref.watch(themeModeProvider);
    // Installs the shortcut listener and consumes any cold-start tab.
    ref.watch(launchControllerProvider);
    // Mirrors pairing, mascot presence and health into the home widget.
    ref.watch(widgetPresenceControllerProvider);

    final Widget home;
    if (pairing.isLoading && !pairing.hasValue) {
      home = const _Splash();
    } else if (pairing.value == null) {
      home = const PairingScreen();
    } else {
      home = const HomeShell();
    }

    final brightness = switch (mode) {
      ThemeMode.light => Brightness.light,
      ThemeMode.dark => Brightness.dark,
      ThemeMode.system => MediaQuery.platformBrightnessOf(context),
    };

    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: CortexTheme.overlayStyle(brightness),
      child: MaterialApp(
        title: 'Cortex',
        debugShowCheckedModeBanner: false,
        theme: CortexTheme.light(),
        darkTheme: CortexTheme.dark(),
        themeMode: mode,
        home: ShareIntake(child: home),
      ),
    );
  }
}

class _Splash extends StatelessWidget {
  const _Splash();

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(child: Mascot(state: MascotState.idle, size: MascotSize.hero)),
    );
  }
}
