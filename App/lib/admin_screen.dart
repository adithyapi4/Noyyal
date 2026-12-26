import 'package:flutter/material.dart';

import 'activity_screen.dart';
import 'api.dart';
import 'dialogs.dart';
import 'main.dart' show navKey;
import 'models.dart';

/// Admin only: add and remove systems, create users, choose who sees which system.
class AdminScreen extends StatelessWidget {
  const AdminScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return DefaultTabController(
      length: 3,
      child: Scaffold(
        appBar: AppBar(
          title: const Text('Manage'),
          bottom: const TabBar(
              tabs: [Tab(text: 'Systems'), Tab(text: 'Users'), Tab(text: 'Activity')]),
        ),
        body: const TabBarView(children: [_SystemsTab(), _UsersTab(), ActivityTab()]),
      ),
    );
  }
}

void _snack(BuildContext context, String message) {
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
}

// =============================================================== systems
class _SystemsTab extends StatefulWidget {
  const _SystemsTab();

  @override
  State<_SystemsTab> createState() => _SystemsTabState();
}

class _SystemsTabState extends State<_SystemsTab> {
  List<Device>? _devices;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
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
      if (!mounted) return;
      setState(() => _error = 'Something unexpected went wrong. Try again.');
    }
  }

  Future<void> _add() async {
    final v = await askForm(
        context,
        'Add a system',
        [
          const FieldSpec('Name', hint: 'e.g. Front lawn'),
          const FieldSpec('Your own password', obscure: true),
        ],
        ok: 'Add');
    if (v == null) return;
    setState(() => _busy = true);
    try {
      final created = await Api.instance.createDevice(v[1], v[0].trim());
      // The password exists only in this dialog, so show it FIRST and on the app's root navigator (it
      // survives leaving this screen), and only then reload the list.
      final dialogContext = navKey.currentContext ?? (mounted ? context : null);
      if (dialogContext != null) {
        await showCredentialsDialog(dialogContext, created.credentials, created.device.name);
      }
      if (mounted) await _load();
    } on ApiException catch (e) {
      // No answer at all: the server may still have finished, and then the password was never shown.
      final hint = e.status == 0
          ? ' The system may have been created anyway: check the list, and if it is there use "Rotate password" to get its password.'
          : '';
      if (mounted) _snack(context, e.message + hint);
    } catch (_) {
      if (mounted) _snack(context, 'Something unexpected went wrong. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _rotate(Device d) async {
    final ok = await confirmDialog(
      context,
      'New password for "${d.name}"?',
      'The current password stops working. The controller stays disconnected until you enter '
          'the new one on its setup page.',
      ok: 'Generate',
    );
    if (!ok || !mounted) return;
    final pw = await askOwnPassword(context, 'Confirm');
    if (pw == null || !mounted) return;
    setState(() => _busy = true);
    try {
      final c = await Api.instance.rotateDevicePassword(d.id, pw);
      final dialogContext = navKey.currentContext ?? (mounted ? context : null);
      if (dialogContext != null) await showCredentialsDialog(dialogContext, c, d.name);
    } on ApiException catch (e) {
      // No answer at all: the server may still have finished, and then the new password was never shown.
      final hint = e.status == 0
          ? ' The password may already have been changed: check the controller, and if it cannot connect, rotate again.'
          : '';
      if (mounted) _snack(context, e.message + hint);
    } catch (_) {
      if (mounted) _snack(context, 'Something unexpected went wrong. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _delete(Device d) async {
    final ok = await confirmDialog(
      context,
      'Delete "${d.name}"?',
      'The system is removed for everyone, together with its schedules and its broker login. '
          'The controller will no longer be able to connect. If the controller is switched off or offline right now, '
          'it keeps its stored schedules and may still water by them until you reset it or flash it '
          'again over USB.',
    );
    if (!ok || !mounted) return;
    final pw = await askOwnPassword(context, 'Delete');
    if (pw == null || !mounted) return;
    setState(() => _busy = true);
    try {
      await Api.instance.deleteDevice(d.id, pw);
    } on ApiException catch (e) {
      if (mounted) _snack(context, e.message);
    } catch (_) {
      if (mounted) _snack(context, 'Something unexpected went wrong. Try again.');
    } finally {
      // Reload either way: the system may already be gone even if a later step failed.
      await _load();
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final devices = _devices;
    return Scaffold(
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _busy ? null : _add,
        icon: const Icon(Icons.add),
        label: const Text('Add system'),
      ),
      body: devices == null
          ? Center(
              child: _error == null
                  ? const CircularProgressIndicator()
                  : Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(_error!, style: TextStyle(color: cs.error)),
                        const SizedBox(height: 12),
                        FilledButton(onPressed: _load, child: const Text('Try again')),
                      ],
                    ),
            )
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.fromLTRB(12, 12, 12, 88),
                children: [
                  if (_busy) const LinearProgressIndicator(),
                  if (devices.isEmpty)
                    const Padding(
                      padding: EdgeInsets.all(32),
                      child: Text('No systems yet. Tap "Add system" to create one.',
                          textAlign: TextAlign.center),
                    ),
                  for (final d in devices)
                    Card(
                      child: ListTile(
                        leading: const Icon(Icons.water_drop_outlined),
                        title: Text(d.name),
                        subtitle: Text(d.id),
                        trailing: PopupMenuButton<String>(
                          onSelected: (v) {
                            if (v == 'password') _rotate(d);
                            if (v == 'delete') _delete(d);
                          },
                          itemBuilder: (_) => const [
                            PopupMenuItem(value: 'password', child: Text('New controller password')),
                            PopupMenuItem(value: 'delete', child: Text('Delete system')),
                          ],
                        ),
                      ),
                    ),
                ],
              ),
            ),
    );
  }
}

// ================================================================ users
class _UsersTab extends StatefulWidget {
  const _UsersTab();

  @override
  State<_UsersTab> createState() => _UsersTabState();
}

class _UsersTabState extends State<_UsersTab> {
  List<AppUser>? _users;
  List<Device> _devices = [];
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final users = await Api.instance.users();
      final devices = await Api.instance.devices();
      if (!mounted) return;
      setState(() {
        _users = users;
        _devices = devices;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    } catch (_) {
      if (!mounted) return;
      setState(() => _error = 'Something unexpected went wrong. Try again.');
    }
  }

  Future<void> _create() async {
    final v = await askForm(
      context,
      'New user',
      [
        const FieldSpec('Username', hint: 'letters, numbers and . _ -'),
        const FieldSpec('Password', obscure: true, hint: 'At least 12 characters'),
        const FieldSpec('Your own password', obscure: true),
      ],
      ok: 'Create',
    );
    if (v == null) return;
    setState(() => _busy = true);
    AppUser? created;
    final adminPw = v[2];
    try {
      created = await Api.instance.createUser(v[2], v[0].trim().toLowerCase(), v[1]);
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(context, e.message);
    } catch (_) {
      if (mounted) _snack(context, 'Something unexpected went wrong. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    // A new user sees nothing until the admin picks systems, so offer that right away.
    if (created != null && mounted && _devices.isNotEmpty) {
      await _chooseSystems(created, adminPassword: adminPw);
    }
  }

  Future<void> _chooseSystems(AppUser u, {String? adminPassword}) async {
    final picked = await showDialog<List<String>>(
      context: context,
      builder: (_) => _AccessDialog(user: u, devices: _devices),
    );
    if (picked == null || !mounted) return;
    // Right after creating a user the password just typed is used again; otherwise it is asked for here.
    var pw = adminPassword;
    if (pw == null) {
      final v = await askForm(context, 'Confirm', [const FieldSpec('Your own password', obscure: true)], ok: 'Save');
      if (v == null || !mounted) return;
      pw = v[0];
    }
    setState(() => _busy = true);
    try {
      await Api.instance.setUserDevices(u.id, pw, picked);
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(context, e.message);
    } catch (_) {
      if (mounted) _snack(context, 'Something unexpected went wrong. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _resetPassword(AppUser u) async {
    final v = await askForm(
      context,
      'New password for ${u.username}',
      [
        const FieldSpec('Your own password', obscure: true),
        const FieldSpec('New password', obscure: true, hint: 'At least 12 characters'),
        const FieldSpec('New password again', obscure: true),
      ],
      ok: 'Change',
    );
    if (v == null || !mounted) return;
    if (v[1] != v[2]) {
      _snack(context, 'The two new passwords are not the same');
      return;
    }
    setState(() => _busy = true);
    try {
      await Api.instance.resetUserPassword(u.id, v[0], v[1]);
      if (mounted) _snack(context, 'Password changed for ${u.username}');
    } on ApiException catch (e) {
      if (mounted) _snack(context, e.message);
    } catch (_) {
      if (mounted) _snack(context, 'Something unexpected went wrong. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _delete(AppUser u) async {
    final ok = await confirmDialog(
      context,
      'Delete ${u.username}?',
      'They are signed out and lose access. The systems themselves are not affected.',
    );
    if (!ok || !mounted) return;
    final pw = await askOwnPassword(context, 'Delete');
    if (pw == null || !mounted) return;
    setState(() => _busy = true);
    try {
      await Api.instance.deleteUser(u.id, pw);
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(context, e.message);
    } catch (_) {
      if (mounted) _snack(context, 'Something unexpected went wrong. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String _subtitle(AppUser u) {
    if (u.isAdmin) return 'Admin · sees every system';
    final n = u.deviceIds.length;
    return n == 0 ? 'No systems yet' : (n == 1 ? '1 system' : '$n systems');
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final users = _users;
    final myId = Api.instance.me?.id;
    return Scaffold(
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _busy ? null : _create,
        icon: const Icon(Icons.person_add),
        label: const Text('Add user'),
      ),
      body: users == null
          ? Center(
              child: _error == null
                  ? const CircularProgressIndicator()
                  : Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(_error!, style: TextStyle(color: cs.error)),
                        const SizedBox(height: 12),
                        FilledButton(onPressed: _load, child: const Text('Try again')),
                      ],
                    ),
            )
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.fromLTRB(12, 12, 12, 88),
                children: [
                  if (_busy) const LinearProgressIndicator(),
                  for (final u in users)
                    Card(
                      child: ListTile(
                        leading: Icon(u.isAdmin ? Icons.shield_outlined : Icons.person_outline),
                        title: Text(u.id == myId ? '${u.username} (you)' : u.username),
                        subtitle: Text(_subtitle(u)),
                        onTap: u.isAdmin || _busy ? null : () => _chooseSystems(u),
                        trailing: PopupMenuButton<String>(
                          onSelected: (v) {
                            if (v == 'systems') _chooseSystems(u);
                            if (v == 'password') _resetPassword(u);
                            if (v == 'delete') _delete(u);
                          },
                          itemBuilder: (_) => [
                            if (!u.isAdmin)
                              const PopupMenuItem(value: 'systems', child: Text('Choose systems')),
                            // your own password: Account, Change password (the server refuses it here)
                            if (u.id != myId)
                              const PopupMenuItem(value: 'password', child: Text('Set password')),
                            if (u.id != myId)
                              const PopupMenuItem(value: 'delete', child: Text('Delete user')),
                          ],
                        ),
                      ),
                    ),
                ],
              ),
            ),
    );
  }
}

/// A checklist of systems for one user. Returns the chosen ids, or null if cancelled.
class _AccessDialog extends StatefulWidget {
  const _AccessDialog({required this.user, required this.devices});

  final AppUser user;
  final List<Device> devices;

  @override
  State<_AccessDialog> createState() => _AccessDialogState();
}

class _AccessDialogState extends State<_AccessDialog> {
  late final Set<String> _picked = widget.user.deviceIds.toSet();

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('Systems for ${widget.user.username}'),
      content: SizedBox(
        width: double.maxFinite,
        child: widget.devices.isEmpty
            ? const Text('There are no systems yet. Add one on the Systems tab first.')
            : ListView(
                shrinkWrap: true,
                children: [
                  for (final d in widget.devices)
                    CheckboxListTile(
                      contentPadding: EdgeInsets.zero,
                      title: Text(d.name),
                      subtitle: Text(d.id),
                      value: _picked.contains(d.id),
                      onChanged: (on) => setState(() {
                        if (on == true) {
                          _picked.add(d.id);
                        } else {
                          _picked.remove(d.id);
                        }
                      }),
                    ),
                ],
              ),
      ),
      // With no systems there is nothing to choose, so the dialog is just a message with OK.
      actions: widget.devices.isEmpty
          ? [
              FilledButton(
                onPressed: () => Navigator.of(context).pop(),
                child: const Text('OK'),
              ),
            ]
          : [
              TextButton(
                onPressed: () => Navigator.of(context).pop(),
                child: const Text('Cancel'),
              ),
              FilledButton(
                onPressed: () => Navigator.of(context).pop(_picked.toList()),
                child: const Text('Save'),
              ),
            ],
    );
  }
}
