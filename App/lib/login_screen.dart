import 'package:flutter/material.dart';
import 'package:flutter/services.dart' show AutofillHints;

import 'api.dart';

/// Optional: bake your address into the app so it is never typed, with
///   flutter run --dart-define=SERVER_URL=https://your-address
const String _defaultServer = String.fromEnvironment('SERVER_URL', defaultValue: 'https://');

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _url = TextEditingController();
  final _user = TextEditingController();
  final _pass = TextEditingController();
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    // Remembered address after the first sign-in; otherwise just "https://" to type after.
    _url.text = Api.instance.baseUrl ?? _defaultServer;
  }

  @override
  void dispose() {
    _url.dispose();
    _user.dispose();
    _pass.dispose();
    super.dispose();
  }

  /// "name.ts.net:8443" -> "https://name.ts.net:8443". Returns null if unusable.
  String? _normalizeUrl(String raw) {
    var u = raw.trim();
    if (u.isEmpty) return null;
    final lower = u.toLowerCase();
    if (lower.startsWith('http://')) return null; // the app only talks over HTTPS
    if (lower.startsWith('https://')) {
      u = 'https://${u.substring(8)}'; // HTTPS:// typed in capitals
    } else {
      u = 'https://$u';
    }
    while (u.endsWith('/')) {
      u = u.substring(0, u.length - 1);
    }
    final uri = Uri.tryParse(u);
    if (uri == null || uri.host.isEmpty || uri.scheme != 'https') return null;
    // Only https://host[:port]: no user name or password, no path, no query, no fragment.
    if (uri.userInfo.isNotEmpty || uri.hasQuery || uri.hasFragment || uri.path.isNotEmpty) return null;
    return u;
  }

  Future<void> _submit() async {
    if (_busy) return;
    final url = _normalizeUrl(_url.text);
    if (url == null) {
      setState(() => _error = 'Enter just the server address, like name.ts.net:8443 (no path, user name or query)');
      return;
    }
    if (_user.text.trim().isEmpty || _pass.text.isEmpty) {
      setState(() => _error = 'Enter your username and password');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await Api.instance.login(url, _user.text.trim().toLowerCase(), _pass.text);
      // On success the app switches to the home screen by itself.
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      // anything else (the phone's secure storage, an answer of an unexpected shape): still say something
      if (mounted) setState(() => _error = 'Could not sign in. Check the server address and try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Icon(Icons.water_drop, size: 56, color: cs.primary),
                  const SizedBox(height: 8),
                  Text('Noyyal',
                      textAlign: TextAlign.center,
                      style: Theme.of(context).textTheme.headlineMedium),
                  const SizedBox(height: 32),
                  TextField(
                    controller: _url,
                    keyboardType: TextInputType.url,
                    autocorrect: false,
                    decoration: const InputDecoration(
                      labelText: 'Server address',
                      hintText: 'https://…',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _user,
                    autocorrect: false,
                    autofillHints: const [AutofillHints.username],
                    decoration: const InputDecoration(
                      labelText: 'Username',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _pass,
                    obscureText: true,
                    autofillHints: const [AutofillHints.password],
                    onSubmitted: (_) => _submit(),
                    decoration: const InputDecoration(
                      labelText: 'Password',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  if (_error != null) ...[
                    const SizedBox(height: 12),
                    Text(_error!, style: TextStyle(color: cs.error)),
                  ],
                  const SizedBox(height: 20),
                  FilledButton(
                    onPressed: _busy ? null : _submit,
                    child: _busy
                        ? const SizedBox(
                            height: 20,
                            width: 20,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Text('Sign in'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
