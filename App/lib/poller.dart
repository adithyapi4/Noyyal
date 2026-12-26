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
  bool _paused = false;

  /// Stops ticking while another screen covers this one (it has its own polling); [resume] starts again.
  void pause() {
    _paused = true;
    _timer?.cancel();
    _timer = null;
  }

  void resume() {
    _paused = false;
    _begin();
  }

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
    if (_paused) return;
    _timer = Timer.periodic(interval, (_) => _tick());
  }

  Future<void> _tick() async {
    if (_running) return;
    _running = true;
    try {
      await onTick();
    } catch (_) {
      // A screen's own error handling covers the expected failures; anything else (an answer the app
      // cannot read, say) must not escape from a timer as an unhandled error on every tick. The next tick tries again.
    } finally {
      _running = false;
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      if (_paused) return;
      _begin();
      _tick();
    } else {
      _timer?.cancel();
      _timer = null;
    }
  }
}
