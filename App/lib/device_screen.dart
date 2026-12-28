import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';

import 'api.dart';
import 'dialogs.dart';
import 'format.dart';
import 'models.dart';
import 'poller.dart';
import 'schedule_editor.dart';

class DeviceScreen extends StatefulWidget {
  const DeviceScreen({super.key, required this.initial});

  final Device initial;

  @override
  State<DeviceScreen> createState() => _DeviceScreenState();
}

class _DeviceScreenState extends State<DeviceScreen> {
  late Device _d;
  DateTime _fetchedAt = DateTime.now();
  late final Poller _poller;
  Timer? _tick;
  int _durSec = 600; // how long "Start watering" will run
  int _inFlight = 0; // commands and saves in flight: the buttons come back only when the LAST one is done
  bool get _busy => _inFlight > 0;
  String? _error; // shown as a banner when the server cannot be reached

  bool get _isAdmin => Api.instance.me?.isAdmin ?? false;

  @override
  void initState() {
    super.initState();
    _d = widget.initial;
    _durSec = min(600, _d.config.maxRunSec);
    _poller = Poller(const Duration(seconds: 3), _refresh)..start();
    // Count the time-left display down every second between server updates.
    _tick = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted && _d.status.isOn) setState(() {});
    });
  }

  @override
  void dispose() {
    _poller.stop();
    _tick?.cancel();
    super.dispose();
  }

  // ------------------------------------------------------------ data
  Future<void> _refresh() async {
    try {
      final d = await Api.instance.device(_d.id);
      if (!mounted) return;
      setState(() {
        _d = d;
        _fetchedAt = DateTime.now();
        _error = null;
        if (_durSec > d.config.maxRunSec) _durSec = d.config.maxRunSec;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.status == 404) {
        // removed, or no longer shared with you. Leave this screen, but only if it is the one in front:
        // with a dialog open, pop() would close the dialog instead.
        if (ModalRoute.of(context)?.isCurrent ?? false) Navigator.of(context).pop();
        return;
      }
      setState(() => _error = e.message);
    } catch (_) {
      if (!mounted) return;
      setState(() => _error = 'Unexpected answer from the server');
    }
  }

  int get _remaining {
    final s = _d.status;
    if (!s.isOn) return 0;
    final left = s.remainingSec - DateTime.now().difference(_fetchedAt).inSeconds;
    return left < 0 ? 0 : left;
  }

  void _snack(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
  }

  /// Runs a command, then re-reads the status shortly after.
  Future<void> _command(Future<void> Function() action) async {
    setState(() => _inFlight++);
    try {
      await action();
      await Future<void>.delayed(const Duration(milliseconds: 800));
      await _refresh();
    } on ApiException catch (e) {
      _snack(e.message);
    } catch (_) {
      _snack('Something went wrong. Check the connection and try again.');
    } finally {
      if (mounted) setState(() => _inFlight = _inFlight > 0 ? _inFlight - 1 : 0);
    }
  }

  Future<void> _saveConfig(
      {String? name,
      int? maxRunSec,
      int? maxDailySec,
      bool? catchUp,
      List<Schedule>? schedules,
      int? baseVer,
      String? adminPassword}) async {
    setState(() => _inFlight++);
    try {
      final d = await Api.instance
          .saveConfig(_d.id,
              name: name,
              maxRunSec: maxRunSec,
              maxDailySec: maxDailySec,
              catchUp: catchUp,
              schedules: schedules,
              baseVer: baseVer ?? _d.config.version,
              adminPassword: adminPassword);
      if (mounted) {
        setState(() {
          _d = d;
          _fetchedAt = DateTime.now();
          if (_durSec > d.config.maxRunSec) _durSec = d.config.maxRunSec;
        });
      }
    } on ApiException catch (e) {
      _snack(e.message);
      if (e.status == 409) await _refresh(); // someone else saved first: show their settings
    } catch (_) {
      _snack('Something went wrong. Check the connection and try again.');
    } finally {
      if (mounted) setState(() => _inFlight = _inFlight > 0 ? _inFlight - 1 : 0);
    }
  }

  // ------------------------------------------------------------ schedules
  Future<void> _editSchedule(int? index) async {
    // The settings this edit starts from. The screen refreshes itself every few seconds, also while the
    // dialog is open: if someone else saved in the meantime, this edit is stale and must not go out.
    final baseVer = _d.config.version;
    final list = _d.config.schedules;
    final initial = index == null
        ? Schedule(en: true, days: 127, h: 6, m: 0, dur: min(600, _d.config.maxRunSec))
        : list[index].copy();
    final result = await showDialog<ScheduleEditResult>(
      context: context,
      builder: (_) => ScheduleEditor(
        initial: initial,
        tzMin: _d.config.tzMin,
        maxRunSec: _d.config.maxRunSec,
        canDelete: index != null,
      ),
    );
    if (result == null) return;
    if (_d.config.version != baseVer) {
      _snack('The settings were changed by someone else while you were editing. Look at them and try again.');
      await _refresh();
      return;
    }
    final updated = list.map((s) => s.copy()).toList();
    if (result.delete) {
      updated.removeAt(index!);
    } else if (index == null) {
      updated.add(result.schedule!);
    } else {
      updated[index] = result.schedule!;
    }
    await _saveConfig(schedules: updated, baseVer: baseVer);
  }

  Future<void> _toggleSchedule(int index, bool enabled) async {
    final baseVer = _d.config.version;
    final updated = _d.config.schedules.map((s) => s.copy()).toList();
    updated[index].en = enabled;
    await _saveConfig(schedules: updated, baseVer: baseVer);
  }

  // ------------------------------------------------------------ admin settings
  Future<void> _editSettings() async {
    final baseVer = _d.config.version; // the settings this edit starts from (see _editSchedule)
    final name = TextEditingController(text: _d.name);
    final maxMin = TextEditingController(text: fmtMinutes(_d.config.maxRunSec));
    final maxDayH = TextEditingController(text: fmtHours(_d.config.maxDailySec));
    var catchUp = _d.config.catchUp;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlg) => AlertDialog(
        title: const Text('System settings'),
        content: SingleChildScrollView(child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: name,
              decoration: const InputDecoration(labelText: 'Name'),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: maxMin,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(
                labelText: 'Maximum water time (minutes)',
                helperText: 'No run, manual or scheduled, can be longer than this.',
                helperMaxLines: 2,
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: maxDayH,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(
                labelText: 'Maximum water per day (hours)',
                helperText: 'The most the valve may be open in total in any 24 hours. '
                    'The controller counts it itself, whatever the clock says.',
                helperMaxLines: 3,
              ),
            ),
            const SizedBox(height: 8),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Catch up after a restart'),
              subtitle: const Text(
                  'If power returns while a schedule is still within its time window, '
                  'water for the time that is left.'),
              value: catchUp,
              onChanged: (v) => setDlg(() => catchUp = v),
            ),
          ],
        )),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
        ],
        ),
      ),
    );
    // (The controllers are not disposed here on purpose: the dialog is still animating
    // out and disposing them now would crash it. They are garbage-collected with this call.)
    final newName = name.text.trim();
    final minutes = double.tryParse(maxMin.text.trim().replaceAll(',', '.'));
    final hours = double.tryParse(maxDayH.text.trim().replaceAll(',', '.'));
    if (ok != true) return;
    // (also bounded: 1e307 is finite, but times 60 it is not, and .round() throws on infinity)
    if (minutes == null || !minutes.isFinite || minutes.abs() > 1e6) {
      _snack('Enter the maximum water time as a number of minutes');
      return;
    }
    if (hours == null || !hours.isFinite || hours.abs() > 1e5) {
      _snack('Enter the maximum water per day as a number of hours');
      return;
    }
    if (_d.config.version != baseVer) {
      _snack('The settings were changed by someone else while you were editing. Look at them and try again.');
      await _refresh();
      return;
    }
    // Send only what the admin actually changed. The dialog shows rounded values (hours with two decimals),
    // so resending an untouched field would silently change it (4799 s shows as 1.33 h and would be saved as 4788 s).
    final newMaxRun = (minutes * 60).round();
    final newMaxDaily = (hours * 3600).round();
    final shownMin = fmtMinutes(_d.config.maxRunSec);
    final shownHrs = fmtHours(_d.config.maxDailySec);
    final runChanged = maxMin.text.trim().replaceAll(',', '.') != shownMin && newMaxRun != _d.config.maxRunSec;
    final dailyChanged = maxDayH.text.trim().replaceAll(',', '.') != shownHrs && newMaxDaily != _d.config.maxDailySec;
    final nameChanged = newName.isNotEmpty && newName != _d.name;
    final catchChanged = catchUp != _d.config.catchUp;
    if (!runChanged && !dailyChanged && !nameChanged && !catchChanged) return;
    // Raising a limit needs the admin's own password (lowering never does).
    String? adminPw;
    final raising = (runChanged && newMaxRun > _d.config.maxRunSec) ||
        (dailyChanged && newMaxDaily > _d.config.maxDailySec);
    if (raising) {
      final v = await askForm(context, 'Raising a limit',
          [const FieldSpec('Your own password', obscure: true)], ok: 'Save');
      if (v == null || !mounted) return;
      adminPw = v[0];
    }
    await _saveConfig(
      name: nameChanged ? newName : null,
      maxRunSec: runChanged ? newMaxRun : null,
      maxDailySec: dailyChanged ? newMaxDaily : null,
      catchUp: catchChanged ? catchUp : null,
      baseVer: baseVer,
      adminPassword: adminPw,
    );
  }

  // ------------------------------------------------------------ pieces
  Widget _banner(String text, {required bool error}) {
    final cs = Theme.of(context).colorScheme;
    return Card(
      color: error ? cs.errorContainer : cs.tertiaryContainer,
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Text(
          text,
          style: TextStyle(color: error ? cs.onErrorContainer : cs.onTertiaryContainer),
        ),
      ),
    );
  }

  Widget _statusCard() {
    final cs = Theme.of(context).colorScheme;
    final s = _d.status;
    final String title;
    final String? detail;
    final IconData icon;
    final Color color;

    if (s.online == null) {
      title = 'Waiting for the system…';
      detail = null;
      icon = Icons.hourglass_empty;
      color = cs.outline;
    } else if (s.online == false) {
      title = 'Offline';
      detail = 'It keeps its schedules and closes the valve on its own timer.';
      icon = Icons.cloud_off;
      color = cs.error;
    } else if (s.isOn) {
      title = 'Watering · ${fmtClock(_remaining)} left';
      detail = switch (s.source) {
        'schedule' => 'Started by a schedule',
        'catchup' => 'Resumed by a schedule after a restart',
        _ => 'Started manually',
      };
      icon = Icons.water_drop;
      color = cs.primary;
    } else {
      title = 'Off';
      detail = null;
      icon = Icons.water_drop_outlined;
      color = cs.outline;
    }

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Row(
          children: [
            Icon(icon, size: 40, color: color),
            const SizedBox(width: 16),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: Theme.of(context).textTheme.titleLarge),
                  if (detail != null) Text(detail),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  List<int> get _durationOptions {
    final max = _d.config.maxRunSec;
    final options = <int>[60, 180, 300, 600, 900, 1800, 3600].where((s) => s <= max).toList();
    if (!options.contains(max)) options.add(max);
    options.sort();
    return options;
  }

  Widget _controlsCard() {
    final s = _d.status;
    final max = _d.config.maxRunSec;
    final canStart = !_busy && s.online == true && !s.isOn;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Water now', style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              children: [
                for (final sec in _durationOptions)
                  ChoiceChip(
                    label: Text(sec == max ? '${fmtLength(sec)} (max)' : fmtLength(sec)),
                    selected: _durSec == sec,
                    onSelected: (_) => setState(() => _durSec = sec),
                  ),
              ],
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: FilledButton.icon(
                    onPressed: canStart
                        ? () => _command(() => Api.instance.valveOn(_d.id, _durSec))
                        : null,
                    icon: const Icon(Icons.play_arrow),
                    label: const Text('Start'),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: FilledButton.tonalIcon(
                    // Always available, even while another request is waiting: stopping is the safe action.
                    onPressed: () => _command(() => Api.instance.valveOff(_d.id)),
                    icon: const Icon(Icons.stop),
                    label: const Text('Stop'),
                  ),
                ),
              ],
            ),
            if (_d.command != null) _commandLine(_d.command!),
          ],
        ),
      ),
    );
  }

  /// "Sent" is not "done": show what the controller actually answered.
  Widget _commandLine(CommandInfo c) {
    final cs = Theme.of(context).colorScheme;
    final (IconData icon, Color color) = switch (c.status) {
      'confirmed' => (Icons.check_circle_outline, cs.primary),
      'sent' => (Icons.hourglass_top, cs.outline),
      'noop' => (Icons.info_outline, cs.outline),     // e.g. a Start while it was already watering
      _ => (Icons.error_outline, cs.error),
    };
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, size: 18, color: color),
          const SizedBox(width: 8),
          Expanded(child: Text(c.message, style: TextStyle(color: color))),
        ],
      ),
    );
  }

  Widget _schedulesCard() {
    final list = _d.config.schedules;
    return Card(
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
              child: Text('Schedules', style: Theme.of(context).textTheme.titleMedium),
            ),
            if (list.isEmpty)
              const Padding(
                padding: EdgeInsets.fromLTRB(16, 12, 16, 4),
                child: Text('No schedules yet.'),
              ),
            for (var i = 0; i < list.length; i++)
              ListTile(
                title: Text('${fmtTime(list[i].h, list[i].m)} · ${fmtLength(list[i].dur)}'),
                subtitle: Text(repeatSummary(list[i])),
                trailing: Switch(
                  value: list[i].en,
                  onChanged: _busy ? null : (v) => _toggleSchedule(i, v),
                ),
                onTap: _busy ? null : () => _editSchedule(i),
              ),
            if (list.length < 3)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8),
                child: TextButton.icon(
                  onPressed: _busy ? null : () => _editSchedule(null),
                  icon: const Icon(Icons.add),
                  label: const Text('Add schedule'),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _infoLine() {
    final s = _d.status;
    final parts = <String>[
      'Maximum water time ${fmtLength(_d.config.maxRunSec)}',
      'Per day ${fmtLength(_d.config.maxDailySec)}'
          '${s.dailyLeftSec != null ? ' (${fmtLength(s.dailyLeftSec!)} left)' : ''}',
      if (s.rssi != null) 'Signal ${s.rssi} dBm',
      if (s.fw != null) 'Firmware ${s.fw}',
    ];
    return Padding(
      padding: const EdgeInsets.all(8),
      child: Text(
        parts.join(' · '),
        textAlign: TextAlign.center,
        style: Theme.of(context).textTheme.bodySmall,
      ),
    );
  }

  Future<void> _setNotify(bool on) async {
    final before = _d;
    setState(() => _d = Device(
        id: before.id,
        name: before.name,
        config: before.config,
        status: before.status,
        command: before.command,
        notify: on));
    try {
      final d = await Api.instance.setNotifications(_d.id, on);
      if (mounted) setState(() => _d = d);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _d = before);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    } catch (_) {
      if (!mounted) return;
      setState(() => _d = before);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Something unexpected went wrong. Try again.')));
    }
  }

  Widget _notifyCard() {
    return Card(
      child: SwitchListTile(
        secondary: Icon(_d.notify ? Icons.notifications_active_outlined : Icons.notifications_off_outlined),
        title: const Text('Notifications'),
        subtitle: const Text('Tell me when this system starts and stops watering. '
            'This only affects you.'),
        value: _d.notify,
        onChanged: _setNotify,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = _d.status;
    return Scaffold(
      appBar: AppBar(
        title: Text(_d.name),
        actions: [
          if (_isAdmin)
            IconButton(
              icon: const Icon(Icons.settings),
              tooltip: 'System settings',
              onPressed: _busy ? null : _editSettings,
            ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _refresh,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.all(16),
          children: [
            if (_error != null) _banner(_error!, error: true),
            if (s.configApplied == false)
              _banner('Waiting for the system to confirm the latest settings…', error: false),
            if (s.timeOk == false)
              _banner('The system\'s clock is not set yet, so schedules are paused.',
                  error: false),
            _statusCard(),
            const SizedBox(height: 12),
            _controlsCard(),
            const SizedBox(height: 12),
            _schedulesCard(),
            const SizedBox(height: 12),
            _notifyCard(),
            const SizedBox(height: 4),
            _infoLine(),
          ],
        ),
      ),
    );
  }
}
