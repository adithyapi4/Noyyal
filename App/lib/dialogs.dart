// Small reusable dialogs for the admin screens.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'models.dart';

class FieldSpec {
  const FieldSpec(this.label, {this.obscure = false, this.hint});

  final String label;
  final bool obscure;
  final String? hint;
}

/// Asks for one or more text values. Returns them in order, or null if cancelled.
Future<List<String>?> askForm(
  BuildContext context,
  String title,
  List<FieldSpec> fields, {
  String ok = 'OK',
}) {
  return showDialog<List<String>>(
    context: context,
    builder: (_) => _FormDialog(title: title, fields: fields, ok: ok),
  );
}

class _FormDialog extends StatefulWidget {
  const _FormDialog({required this.title, required this.fields, required this.ok});

  final String title;
  final List<FieldSpec> fields;
  final String ok;

  @override
  State<_FormDialog> createState() => _FormDialogState();
}

class _FormDialogState extends State<_FormDialog> {
  late final List<TextEditingController> _c =
      List.generate(widget.fields.length, (_) => TextEditingController());

  @override
  void dispose() {
    for (final c in _c) {
      c.dispose();
    }
    super.dispose();
  }

  String? _problem;

  void _submit() {
    final values = _c.map((c) => c.text).toList();
    if (values.any((v) => v.trim().isEmpty)) {
      setState(() => _problem = 'Fill in every field');
      return;
    }
    Navigator.of(context).pop(values);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(widget.title),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            for (var i = 0; i < widget.fields.length; i++)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: TextField(
                  controller: _c[i],
                  obscureText: widget.fields[i].obscure,
                  autofocus: i == 0,
                  autocorrect: false,
                  onChanged: (_) {
                    if (_problem != null) setState(() => _problem = null);
                  },
                  onSubmitted: i == widget.fields.length - 1 ? (_) => _submit() : null,
                  decoration: InputDecoration(
                    labelText: widget.fields[i].label,
                    helperText: widget.fields[i].hint,
                  ),
                ),
              ),
            if (_problem != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(_problem!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Cancel')),
        FilledButton(onPressed: _submit, child: Text(widget.ok)),
      ],
    );
  }
}

Future<bool> confirmDialog(
  BuildContext context,
  String title,
  String text, {
  String ok = 'Delete',
}) async {
  final result = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: Text(text),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: Text(ok)),
      ],
    ),
  );
  return result == true;
}

/// Copies a password and empties the clipboard again after a minute, if it still holds it.
/// (Flutter cannot mark the clip as sensitive without native Android code; this is the simple version.)
Future<void> _copySecret(String value) async {
  await Clipboard.setData(ClipboardData(text: value));
  Future.delayed(const Duration(seconds: 60), () async {
    try {
      final now = await Clipboard.getData(Clipboard.kTextPlain);
      if (now?.text == value) await Clipboard.setData(const ClipboardData(text: ''));
    } catch (_) {
      // Android may refuse clipboard access once the app is in the background: nothing to do.
    }
  });
}

Widget _copyRow(BuildContext context, String label, String value) {
  return ListTile(
    contentPadding: EdgeInsets.zero,
    title: Text(label, style: Theme.of(context).textTheme.bodySmall),
    subtitle: SelectableText(
      value,
      style: const TextStyle(fontFamily: 'monospace', fontSize: 16),
    ),
    trailing: IconButton(
      icon: const Icon(Icons.copy),
      tooltip: 'Copy',
      onPressed: () => _copySecret(value),
    ),
  );
}

/// Shows the controller's login. The password is only available right now.
Future<void> showCredentialsDialog(
  BuildContext context,
  Credentials credentials,
  String systemName,
) {
  return showDialog<void>(
    context: context,
    barrierDismissible: false,
    // Android's Back button must not close it either: the password is shown only once.
    builder: (ctx) => PopScope(
      canPop: false,
      child: AlertDialog(
      title: Text('Set up "$systemName"'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'Enter these on the controller\'s setup page (the "GardenValve-Setup" wifi, which has its own password from the firmware). '
              'The password is shown only now, so copy it before closing.',
            ),
            const SizedBox(height: 12),
            _copyRow(ctx, 'Device ID', credentials.deviceId),
            _copyRow(ctx, 'Password', credentials.password),
            const SizedBox(height: 8),
            const Text('The setup page also asks for your home server\'s LAN IP address.'),
          ],
        ),
      ),
      actions: [
        FilledButton(onPressed: () => Navigator.pop(ctx), child: const Text('Done')),
      ],
    ),
    ),
  );
}

/// The signed-in admin's OWN password, for the actions a stolen session must not be able to do alone
/// (delete, rotate, raise a limit...). Returns null when the person cancels.
Future<String?> askOwnPassword(BuildContext context, String ok) async {
  final v = await askForm(context, 'Your own password', [const FieldSpec('Your own password', obscure: true)], ok: ok);
  return v == null ? null : v[0];
}
