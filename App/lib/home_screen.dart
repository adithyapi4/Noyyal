import 'package:flutter/material.dart';

import 'admin_screen.dart';
import 'api.dart';
import 'device_screen.dart';
import 'dialogs.dart';
import 'format.dart';
import 'models.dart';
import 'poller.dart';
import 'push.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  List<Device>? _devices;
  String? _error;
  late final Poller _poller;

  bool get _isAdmin => Api.instance.me?.isAdmin ?? false;

  @override
  void initState() {
    super.initState();
    _load();
    Push.register();
    _poller = Poller(const Duration(seconds: 5), _load)..start();
  }

  @override
  void dispose() {
    _poller.stop();
    super.dispose();
  }

  int _ticks = 0;

  Future<void> _load() async {
    try {
      // The role is re-read about once a minute (and after every screen), so an admin demoted on the server
      // stops seeing the admin screens without restarting the app.
      if (Api.instance.me == null || _ticks++ % 12 == 0) await Api.instance.loadMe();
      final list = await Api.instance.devices();
      if (!mounted) return;
      setState(() {
        _devices = list;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    } catch (_) {
      // e.g. an answer the app cannot read: show it like any other error instead of an unhandled one
      // on every poll tick
      if (!mounted) return;
      setState(() => _error = 'Unexpected answer from the server');
    }
  }

  // While a detail screen is open it polls by itself (every 3 s): this list stops asking, and catches up on return.
  Future<void> _open(Device d) async {
    _poller.pause();
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => DeviceScreen(initial: d)));
    if (!mounted) return;
    _poller.resume();
    _ticks = 0;
    _load();
  }

  Future<void> _manage() async {
    _poller.pause();
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => const AdminScreen()));
    if (!mounted) return;
    _poller.resume();
    _ticks = 0;
    _load();
  }

  Future<void> _changePassword() async {
    final v = await askForm(
      context,
      'Change password',
      [
        const FieldSpec('Current password', obscure: true),
        const FieldSpec('New password', obscure: true, hint: 'At least 12 characters'),
        const FieldSpec('New password again', obscure: true),
      ],
      ok: 'Change',
    );
    if (v == null || !mounted) return;
    if (v[1] != v[2]) {
      ScaffoldMessenger.of(context)
          .showSnackBar(const SnackBar(content: Text('The two new passwords are not the same')));
      return;
    }
    try {
      await Api.instance.changePassword(v[0], v[1]);
      // The server removed this user's push tokens (so a stolen phone stops getting notices): give it this one again.
      Push.register();
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(const SnackBar(content: Text('Password changed')));
      }
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Something unexpected went wrong. Try again.')));
      }
    }
  }

  Future<void> _signOut() async {
    final pushToken = Push.currentToken;
    // The backend sign-out comes FIRST: it is what ends the session (and is kept and retried if it cannot get
    // through). The notification clean-up is best effort and may be cut short if the app is closed.
    await Api.instance.logout(pushToken: pushToken);
    await Push.unregister();
  }

  Widget _leadingIcon(Device d, ColorScheme cs) {
    final s = d.status;
    if (s.online == false) return Icon(Icons.cloud_off, color: cs.error);
    if (s.isOn) return Icon(Icons.water_drop, color: cs.primary);
    return Icon(Icons.water_drop_outlined, color: cs.outline);
  }

  Widget _body() {
    final cs = Theme.of(context).colorScheme;
    final devices = _devices;

    if (devices == null) {
      if (_error != null) {
        return Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(_error!, textAlign: TextAlign.center, style: TextStyle(color: cs.error)),
                const SizedBox(height: 12),
                FilledButton(onPressed: _load, child: const Text('Try again')),
              ],
            ),
          ),
        );
      }
      return const Center(child: CircularProgressIndicator());
    }

    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(12),
        children: [
          if (_error != null)
            Card(
              color: cs.errorContainer,
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Text(_error!, style: TextStyle(color: cs.onErrorContainer)),
              ),
            ),
          if (devices.isEmpty)
            Padding(
              padding: const EdgeInsets.all(32),
              child: Text(
                _isAdmin
                    ? 'No systems yet. Tap the admin icon at the top to add one.'
                    : 'No systems yet. Ask the admin to give you access to one.',
                textAlign: TextAlign.center,
              ),
            ),
          for (final d in devices)
            Card(
              child: ListTile(
                leading: _leadingIcon(d, cs),
                title: Text(d.name),
                subtitle: Text(statusLine(d)),
                trailing: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    if (!d.notify)
                      Icon(Icons.notifications_off_outlined, size: 18, color: cs.outline),
                    const Icon(Icons.chevron_right),
                  ],
                ),
                onTap: () => _open(d),
              ),
            ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final me = Api.instance.me;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Noyyal'),
        actions: [
          if (_isAdmin)
            IconButton(
              icon: const Icon(Icons.admin_panel_settings_outlined),
              tooltip: 'Manage systems and users',
              onPressed: _manage,
            ),
          PopupMenuButton<String>(
            icon: const Icon(Icons.account_circle),
            onSelected: (v) {
              if (v == 'password') _changePassword();
              if (v == 'logout') _signOut();
            },
            itemBuilder: (_) => [
              PopupMenuItem<String>(
                enabled: false,
                child: Text(me == null
                    ? 'Signed in'
                    : '${me.username}${me.isAdmin ? ' (admin)' : ''}'),
              ),
              const PopupMenuItem<String>(value: 'password', child: Text('Change password')),
              const PopupMenuItem<String>(value: 'logout', child: Text('Sign out')),
            ],
          ),
        ],
      ),
      body: _body(),
    );
  }
}
