import 'package:flutter/material.dart';

import 'format.dart';
import 'models.dart';

/// What the editor dialog returns: a saved schedule, or "delete this one".
class ScheduleEditResult {
  ScheduleEditResult.save(Schedule this.schedule) : delete = false;
  ScheduleEditResult.remove()
      : schedule = null,
        delete = true;

  final Schedule? schedule;
  final bool delete;
}

class ScheduleEditor extends StatefulWidget {
  const ScheduleEditor({
    super.key,
    required this.initial,
    required this.tzMin,
    required this.maxRunSec,
    required this.canDelete,
  });

  final Schedule initial;
  final int tzMin; // the system's timezone: "today" for an every-N-days schedule is the system's date
  final int maxRunSec;
  final bool canDelete;

  @override
  State<ScheduleEditor> createState() => _ScheduleEditorState();
}

class _ScheduleEditorState extends State<ScheduleEditor> {
  // Chips run Monday..Sunday; the number is the bit used in the backend's bitmask.
  static const _names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  static const _bits = [1, 2, 3, 4, 5, 6, 0];

  // The "Repeat" choices: 0 = the weekdays picked below, 1 = every day, N >= 2 = every N days.
  static const _intervals = [2, 3, 4, 5, 6, 7, 10, 14];

  late final Schedule _s;
  final _dur = TextEditingController();
  String? _error;
  late int _repeat;
  int? _startChoice; // 0 = today, 1 = tomorrow; null = not chosen (see _anchor)

  @override
  void initState() {
    super.initState();
    _s = widget.initial.copy();
    _dur.text = fmtMinutes(_s.dur);
    _repeat = _s.every >= 2 ? _s.every : (_s.days == 127 ? 1 : 0);
  }

  List<int> get _repeatChoices {
    final all = <int>[0, 1, ..._intervals];
    if (!all.contains(_repeat)) all.add(_repeat);
    return all;
  }

  String _repeatLabel(int r) => r == 0
      ? 'Selected weekdays'
      : r == 1
          ? 'Every day'
          : everyLabel(r);

  // Seconds since 1970-01-01 in the system's local time.
  int get _localNow => DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000 + widget.tzMin * 60;
  int get _today => _localNow ~/ 86400;

  // Today if the start time is still ahead today, otherwise tomorrow.
  int get _defaultStart => (_s.h * 3600 + _s.m * 60) > (_localNow % 86400) ? 0 : 1;

  // An unchanged every-N-days schedule keeps counting from its own first day.
  bool get _keepsAnchor =>
      _repeat >= 2 && widget.initial.every == _repeat && widget.initial.anchor > 0 && _startChoice == null;

  // Today is only possible while the start time is still ahead; after that the first watering would
  // otherwise fall N days later instead of today.
  bool get _todayOpen => (_s.h * 3600 + _s.m * 60) > (_localNow % 86400);
  int get _choice => (_startChoice == 0 && !_todayOpen) ? 1 : (_startChoice ?? _defaultStart);

  int get _anchor => _keepsAnchor ? widget.initial.anchor : _today + _choice;

  @override
  void dispose() {
    _dur.dispose();
    super.dispose();
  }

  Future<void> _pickTime() async {
    final t = await showTimePicker(
      context: context,
      initialTime: TimeOfDay(hour: _s.h, minute: _s.m),
    );
    if (t != null) {
      setState(() {
        _s.h = t.hour;
        _s.m = t.minute;
      });
    }
  }

  void _save() {
    final minutes = double.tryParse(_dur.text.trim().replaceAll(',', '.'));
    if (minutes == null || !minutes.isFinite || minutes.abs() > 1e6) {
      setState(() => _error = 'Enter the duration as a number of minutes');
      return;
    }
    final sec = (minutes * 60).round();
    if (sec < 10) {
      setState(() => _error = 'Duration must be at least 10 seconds (the same minimum as a manual run)');
      return;
    }
    if (sec > widget.maxRunSec) {
      setState(() => _error =
          'At most ${fmtLength(widget.maxRunSec)} (this system\'s maximum water time)');
      return;
    }
    if (_repeat == 0 && _s.days == 0) {
      setState(() => _error = 'Pick at least one day');
      return;
    }
    if (_repeat == 0) {
      _s.every = 0;
      _s.anchor = 0;
    } else if (_repeat == 1) {
      _s.every = 0;
      _s.anchor = 0;
      _s.days = 127;
    } else {
      _s.every = _repeat;
      _s.anchor = _anchor;
      _s.days = 127; // not used in this mode
    }
    _s.dur = sec;
    Navigator.of(context).pop(ScheduleEditResult.save(_s));
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return AlertDialog(
      title: Text(widget.canDelete ? 'Edit schedule' : 'New schedule'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            ListTile(
              contentPadding: EdgeInsets.zero,
              leading: const Icon(Icons.schedule),
              title: Text(fmtTime(_s.h, _s.m), style: Theme.of(context).textTheme.headlineSmall),
              subtitle: const Text('Start time'),
              onTap: _pickTime,
            ),
            const SizedBox(height: 8),
            InputDecorator(
              decoration: const InputDecoration(labelText: 'Repeat', border: OutlineInputBorder()),
              child: DropdownButtonHideUnderline(
                child: DropdownButton<int>(
                  isExpanded: true,
                  value: _repeat,
                  items: [
                    for (final r in _repeatChoices)
                      DropdownMenuItem<int>(value: r, child: Text(_repeatLabel(r))),
                  ],
                  onChanged: (r) => setState(() {
                    if (r == null) return;
                    _repeat = r;
                    if (r == 0 && _s.days == 127) _s.days = 0; // start from a clean slate for hand-picked days
                  }),
                ),
              ),
            ),
            const SizedBox(height: 8),
            if (_repeat == 0)
              Wrap(
                spacing: 6,
                children: [
                  for (var i = 0; i < 7; i++)
                    FilterChip(
                      label: Text(_names[i]),
                      selected: _s.runsOn(_bits[i]),
                      onSelected: (on) => setState(() {
                        final mask = 1 << _bits[i];
                        _s.days = on ? (_s.days | mask) : (_s.days & ~mask);
                      }),
                    ),
                ],
              ),
            if (_repeat >= 2) ...[
              Text(_keepsAnchor
                  ? 'Counting from ${fmtDay(widget.initial.anchor)}. Pick a day to start counting again.'
                  : 'First watering:'),
              const SizedBox(height: 4),
              Wrap(
                spacing: 6,
                children: [
                  for (final off in const [0, 1])
                    ChoiceChip(
                      label: Text('${off == 0 ? 'Today' : 'Tomorrow'} · ${fmtDay(_today + off)}'),
                      selected: !_keepsAnchor && _choice == off,
                      onSelected: (off == 0 && !_todayOpen) ? null : (_) => setState(() => _startChoice = off),
                    ),
                ],
              ),
            ],
            const SizedBox(height: 16),
            TextField(
              controller: _dur,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: InputDecoration(
                labelText: 'Duration (minutes)',
                helperText: 'Maximum ${fmtLength(widget.maxRunSec)}',
                border: const OutlineInputBorder(),
              ),
            ),
            if (_error != null) ...[
              const SizedBox(height: 8),
              Text(_error!, style: TextStyle(color: cs.error)),
            ],
          ],
        ),
      ),
      actions: [
        if (widget.canDelete)
          TextButton(
            onPressed: () => Navigator.of(context).pop(ScheduleEditResult.remove()),
            child: Text('Delete', style: TextStyle(color: cs.error)),
          ),
        TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Cancel')),
        FilledButton(onPressed: _save, child: const Text('Save')),
      ],
    );
  }
}
