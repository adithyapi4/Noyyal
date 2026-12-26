import 'package:flutter/material.dart';

import 'api.dart';
import 'models.dart';

/// Admin only: the permanent record of who did what, newest first.
class ActivityTab extends StatefulWidget {
  const ActivityTab({super.key});

  @override
  State<ActivityTab> createState() => _ActivityTabState();
}

class _ActivityTabState extends State<ActivityTab> {
  final List<ActivityItem> _items = [];
  String? _error;
  bool _loading = true;
  bool _more = false; // there may be older entries

  @override
  void initState() {
    super.initState();
    _load(reset: true);
  }

  Future<void> _load({bool reset = false}) async {
    setState(() => _loading = true);
    try {
      final page = await Api.instance.activity(before: reset || _items.isEmpty ? null : _items.last.id);
      if (!mounted) return;
      setState(() {
        if (reset) _items.clear();
        _items.addAll(page);
        _more = page.length >= 50;
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) setState(() => _error = 'Something unexpected went wrong. Try again.');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  static const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  String _when(int ts) {
    final t = DateTime.fromMillisecondsSinceEpoch(ts * 1000);
    String two(int n) => n.toString().padLeft(2, '0');
    return '${t.day} ${_months[t.month - 1]}, ${two(t.hour)}:${two(t.minute)}';
  }

  IconData _icon(String kind) => switch (kind) {
        'control' => Icons.water_drop_outlined,
        'config' => Icons.tune,
        'admin' => Icons.admin_panel_settings_outlined,
        'security' => Icons.shield_outlined,
        _ => Icons.memory,
      };

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    if (_items.isEmpty) {
      if (_loading) return const Center(child: CircularProgressIndicator());
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(_error ?? 'Nothing recorded yet.',
                  textAlign: TextAlign.center,
                  style: _error == null ? null : TextStyle(color: cs.error)),
              const SizedBox(height: 12),
              FilledButton(onPressed: () => _load(reset: true), child: const Text('Refresh')),
            ],
          ),
        ),
      );
    }
    return RefreshIndicator(
      onRefresh: () => _load(reset: true),
      child: ListView.separated(
        physics: const AlwaysScrollableScrollPhysics(),
        itemCount: _items.length + (_more ? 1 : 0),
        separatorBuilder: (_, __) => const Divider(height: 1),
        itemBuilder: (context, i) {
          if (i == _items.length) {
            return Padding(
              padding: const EdgeInsets.all(12),
              child: Center(
                child: TextButton(
                  onPressed: _loading ? null : () => _load(),
                  child: const Text('Show older'),
                ),
              ),
            );
          }
          final item = _items[i];
          return ListTile(
            dense: true,
            leading: Icon(_icon(item.kind), color: item.kind == 'security' ? cs.error : cs.primary),
            title: Text(item.text),
            subtitle: Text(_when(item.ts)),
          );
        },
      ),
    );
  }
}
