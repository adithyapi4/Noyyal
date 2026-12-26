import 'dart:async';

import 'package:flutter/widgets.dart';

/// Calls [onTick] every [interval] while the app is in the foreground.
/// Never runs two ticks at once. Pauses in the background, refreshes on return.
class Poller with WidgetsBindingObserver {
  Poller(this.interval, this.onTick);

  final Duration interval;
  final Future<void> Function() onTick;

  Timer? _timer;
  bool _running = false;

  void start() {
    WidgetsBinding.instance.addObserver(this);
    _begin();
  }

  void stop() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    _timer = null;
  }

  void _begin() {
    _timer?.cancel();
    _timer = Timer.periodic(interval, (_) => _tick());
  }

  Future<void> _tick() async {
    if (_running) return;
    _running = true;
    try {
      await onTick();
    } finally {
      _running = false;
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _begin();
      _tick();
    } else {
      _timer?.cancel();
      _timer = null;
    }
  }
}
