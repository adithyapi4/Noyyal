import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/material.dart';

import 'api.dart';
import 'firebase_config.dart';

/// Shown messages while the app is open come through here as a SnackBar.
final scaffoldMessengerKey = GlobalKey<ScaffoldMessengerState>();

/// Watering notifications. When the app is closed or in the background, Android shows
/// them by itself; while the app is open we show a SnackBar instead.
/// Every call is safe to make when push is not set up: it simply does nothing.
class Push {
  static bool _ready = false;
  static String? _token;
  static StreamSubscription<String>? _refreshSub;
  static StreamSubscription<RemoteMessage>? _msgSub;

  static Future<void> init() async {
    if (!firebaseConfigured) return;
    try {
      await Firebase.initializeApp(
        options: const FirebaseOptions(
          apiKey: firebaseApiKey,
          appId: firebaseAppId,
          messagingSenderId: firebaseSenderId,
          projectId: firebaseProjectId,
        ),
      );
      _ready = true;
    } catch (_) {
      _ready = false; // never stop the app from starting because of push
    }
  }

  /// Ask permission (Android 13+), get this phone's token and give it to the backend.
  static Future<void> register() async {
    if (!_ready) return;
    try {
      final fm = FirebaseMessaging.instance;
      final settings = await fm.requestPermission();
      if (settings.authorizationStatus == AuthorizationStatus.denied) return;
      // The in-app notification listener goes first: whatever happens to the token calls below (no network,
      // the backend down), notifications that arrive while the app is open must still be shown.
      _msgSub ??= FirebaseMessaging.onMessage.listen((m) {
        final n = m.notification;
        if (n == null) return;
        scaffoldMessengerKey.currentState?.showSnackBar(
          SnackBar(content: Text([n.title, n.body].whereType<String>().join('\n'))),
        );
      });
      // Listen for token changes FIRST: if the first token is not ready yet (or giving it to the backend
      // fails), a later refresh must still reach the backend.
      _refreshSub ??= fm.onTokenRefresh.listen((t) async {
        _token = t;
        try {
          await Api.instance.registerPushToken(t);
        } catch (_) {}
      });
      final token = await fm.getToken();
      if (token != null) {
        _token = token;
        await Api.instance.registerPushToken(token);
      }
    } catch (_) {
      // best effort: the app works without notifications
    }
  }

  /// This phone's push token, if it has one (sent along when signing out).
  static String? get currentToken => _token;

  /// Call before signing out so this phone stops receiving this user's notifications.
  static Future<void> unregister() async {
    final token = _token;
    if (!_ready || token == null) return;
    try {
      await Api.instance.unregisterPushToken(token);
    } catch (_) {}
    try {
      // Works without a connection: this phone's registration with Google is dropped, so a notification
      // sent later by the server has nowhere to go even if the call above could not get through.
      await FirebaseMessaging.instance.deleteToken();
    } catch (_) {}
    _token = null;
  }
}
