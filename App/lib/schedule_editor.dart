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
    required this.maxRunSec,
    required this.canDelete,
  });

  final Schedule initial;
  final int maxRunSec;
  final bool canDelete;

  @override
  State<ScheduleEditor> createState() => _ScheduleEditorState();
}

class _ScheduleEditorState extends State<ScheduleEditor> {
  // Chips run Monday..Sunday; the number is the bit used in the backend's bitmask.
  static const _names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  static const _bits = [1, 2, 3, 4, 5, 6, 0];

  late final Schedule _s;
  final _dur = TextEditingController();
  String? _error;

  @override
  void initState() {
    super.initState();
    _s = widget.initial.copy();
    _dur.text = fmtMinutes(_s.dur);
  }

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
    if (sec < 1) {
      setState(() => _error = 'Duration must be more than zero');
      return;
    }
    if (sec > widget.maxRunSec) {
      setState(() => _error =
          'At most ${fmtLength(widget.maxRunSec)} (this system\'s maximum water time)');
      return;
    }
    if (_s.days == 0) {
      setState(() => _error = 'Pick at least one day');
      return;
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
