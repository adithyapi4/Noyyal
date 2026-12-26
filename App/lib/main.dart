import 'package:flutter/material.dart';

import 'api.dart';
import 'home_screen.dart';
import 'login_screen.dart';
import 'push.dart';

final navKey = GlobalKey<NavigatorState>();

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await Api.instance.load();
  await Push.init();
  // If the session ends while a detail screen is open, go back to the root (the login screen).
  Api.instance.signedIn.addListener(() {
    if (!Api.instance.signedIn.value) {
      navKey.currentState?.popUntil((route) => route.isFirst);
    }
  });
  runApp(const NoyyalApp());
}

/// Bright light blue. The accent is tuned per mode: a slightly deeper blue on light
/// backgrounds (so white button text stays readable) and a lighter sky blue on dark ones.
ThemeData _theme(Brightness brightness) {
  final dark = brightness == Brightness.dark;
  final base = ColorScheme.fromSeed(
    seedColor: const Color(0xFF29B6F6),
    brightness: brightness,
  );
  final scheme = base.copyWith(
    primary: dark ? const Color(0xFF4FC3F7) : const Color(0xFF0288D1),
    onPrimary: dark ? const Color(0xFF00324A) : Colors.white,
  );
  return ThemeData(colorScheme: scheme, useMaterial3: true);
}

class NoyyalApp extends StatelessWidget {
  const NoyyalApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Noyyal',
      navigatorKey: navKey,
      scaffoldMessengerKey: scaffoldMessengerKey,
      debugShowCheckedModeBanner: false,
      theme: _theme(Brightness.light),
      darkTheme: _theme(Brightness.dark),
      home: ValueListenableBuilder<bool>(
        valueListenable: Api.instance.signedIn,
        builder: (context, signedIn, _) =>
            signedIn ? const HomeScreen() : const LoginScreen(),
      ),
    );
  }
}
