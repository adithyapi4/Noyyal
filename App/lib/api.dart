// Talks to the garden backend. One instance (Api.instance) is used everywhere.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'models.dart';

class ApiException implements Exception {
  ApiException(this.status, this.message);

  /// HTTP status, or 0 when the server could not be reached at all.
  final int status;
  final String message;

  @override
  String toString() => message;
}

class Api {
  Api._();
  static final Api instance = Api._();

  final _storage = const FlutterSecureStorage();
  final _client = http.Client();

  /// The app shows the login screen when this is false.
  final ValueNotifier<bool> signedIn = ValueNotifier(false);

  String? baseUrl;
  Me? me;
  String? _access;
  String? _refresh;
  Future<bool>? _refreshing;

  // ------------------------------------------------------------ session
  Future<void> load() async {
    try {
      baseUrl = await _storage.read(key: 'baseUrl');
      _refresh = await _storage.read(key: 'refresh');
    } catch (_) {
      // The phone's secure storage can become unreadable (lock-screen or keystore change). Start from the
      // sign-in screen instead of failing at launch every time.
      baseUrl = null;
      _refresh = null;
      try {
        await _storage.deleteAll();
      } catch (_) {}
    }
    signedIn.value = baseUrl != null && _refresh != null;
    unawaited(retryPendingLogout());
  }

  Future<void> login(String url, String username, String password) async {
    final previousUrl = baseUrl;
    baseUrl = url;
    try {
      final data = await _send('POST', '/api/login',
          body: {'username': username, 'password': password}, auth: false);
      await _storeTokens(data as Map<String, dynamic>);
      await _storage.write(key: 'baseUrl', value: url);
      await loadMe();
      signedIn.value = true;
    } catch (_) {
      // A sign-in that did not finish (for example loadMe failed on a network blip) must leave nothing
      // behind: no stored tokens (the next start would be signed in) and no new address in memory.
      try {
        await _clearSession();
        if (previousUrl == null) {
          await _storage.delete(key: 'baseUrl');
        } else {
          await _storage.write(key: 'baseUrl', value: previousUrl);
        }
      } catch (_) {}
      baseUrl = previousUrl;
      rethrow;
    }
  }

  Future<void> logout({String? pushToken}) async {
    final token = _refresh;
    if (token != null && baseUrl != null) {
      // Remember the sign-out first: if the server cannot be reached now, it is sent the next time the app
      // starts with a connection (the refresh token would otherwise stay valid on the server).
      try {
        await _storage.write(
            key: 'pendingLogout',
            value: jsonEncode({'url': baseUrl, 'refresh': token, if (pushToken != null) 'push': pushToken}));
      } catch (_) {}
      await retryPendingLogout();
    }
    await _clearSession();
  }

  /// Sends a sign-out that could not get through earlier (the push token goes along so the server also stops
  /// notifications for this phone). Forgotten once the server has answered; kept while it cannot be reached.
  Future<void> retryPendingLogout() async {
    try {
      final raw = await _storage.read(key: 'pendingLogout');
      if (raw == null) return;
      final m = jsonDecode(raw) as Map<String, dynamic>;
      if (m['url'] != baseUrl) {
        await _storage.delete(key: 'pendingLogout'); // another server now: nothing this app can do about it
        return;
      }
      await _send('POST', '/api/logout',
          body: {'refresh_token': m['refresh'], if (m['push'] != null) 'push_token': m['push']}, auth: false);
      await _storage.delete(key: 'pendingLogout');
    } on ApiException catch (e) {
      if (e.status == 0 || e.status == 429 || e.status >= 500) return; // not reached, or the server is busy or down: it stays queued
      // the server answered (for example "unknown token"): there is nothing left to retry
      try {
        await _storage.delete(key: 'pendingLogout');
      } catch (_) {}
    } catch (_) {
      // no connection: it stays queued for the next start
    }
  }

  Future<void> _clearSession() async {
    _access = null;
    _refresh = null;
    me = null;
    await _storage.delete(key: 'refresh');
    signedIn.value = false;
  }

  Future<void> _storeTokens(Map<String, dynamic> data) async {
    _access = data['access_token'] as String;
    _refresh = data['refresh_token'] as String;
    await _storage.write(key: 'refresh', value: _refresh);
  }

  /// Refresh tokens are single-use, so concurrent callers must share one refresh.
  Future<bool> _refreshTokens() {
    return _refreshing ??= _doRefresh().whenComplete(() => _refreshing = null);
  }

  Future<bool> _doRefresh() async {
    final token = _refresh;
    if (token == null) return false;
    try {
      final data = await _send('POST', '/api/refresh',
          body: {'refresh_token': token}, auth: false);
      // A sign-out, a new sign-in or another refresh while the request was on its way replaced the tokens:
      // this answer belongs to a session that is gone, so it must not be stored.
      if (_refresh != token) return _refresh != null;
      await _storeTokens(data as Map<String, dynamic>);
      return true;
    } on ApiException catch (e) {
      if (e.status == 401) {
        // The same check for a refusal: when the stored token is already a different one, this 401 was about
        // an old token and the newer session is fine.
        if (_refresh != token) return _refresh != null;
        // A password change is replacing the tokens right now: the poll that got here used the old ones. The new
        // ones arrive in a moment, so this is not a sign-out.
        if (_authChanging) return false;
        await _clearSession(); // refresh token expired or revoked: sign in again
        return false;
      }
      rethrow; // network problem: keep the session and let the caller report it
    }
  }

  // ------------------------------------------------------------ requests
  /// [timeout] is longer for create/delete system: the server restarts or reloads the broker there.
  Future<dynamic> _send(String method, String path,
      {Object? body, bool auth = true, Duration timeout = const Duration(seconds: 15)}) async {
    if (auth && _access == null) {
      if (!await _refreshTokens()) throw ApiException(401, 'Please sign in again');
    }
    var res = await _once(method, path, body, auth, timeout);
    if (res.statusCode == 401 && auth) {
      if (!await _refreshTokens()) throw ApiException(401, 'Please sign in again');
      res = await _once(method, path, body, auth, timeout);
    }
    return _decode(res);
  }

  Future<http.Response> _once(
      String method, String path, Object? body, bool auth, Duration timeout) async {
    try {
      final req = http.Request(method, Uri.parse('$baseUrl$path'));
      req.headers['content-type'] = 'application/json';
      if (auth && _access != null) req.headers['authorization'] = 'Bearer $_access';
      if (body != null) req.body = jsonEncode(body);
      // The time limit covers the whole answer, the body too: a server that stalls half way through
      // must not leave a request (and the screen's refresh loop behind it) hanging for ever.
      return await (() async {
        final streamed = await _client.send(req);
        return http.Response.fromStream(streamed);
      })().timeout(timeout);
    } on TimeoutException {
      throw ApiException(0, 'The server did not answer. Check your connection.');
    } on HandshakeException {
      throw ApiException(0, 'Secure connection failed. Check the server address.');
    } on SocketException {
      throw ApiException(0, 'Cannot reach the server. Check the address and your connection.');
    } on http.ClientException {
      throw ApiException(0, 'Cannot reach the server. Check the address and your connection.');
    } on FormatException {
      throw ApiException(0, 'The server address is not valid.');
    }
  }

  dynamic _decode(http.Response res) {
    dynamic json;
    var unreadable = false;
    if (res.bodyBytes.isNotEmpty) {
      try {
        json = jsonDecode(utf8.decode(res.bodyBytes));
      } catch (_) {
        json = null;
        unreadable = true;
      }
    }
    if (res.statusCode >= 200 && res.statusCode < 300) {
      // Every successful answer of this server is JSON (or empty). Anything else (a Wi-Fi sign-in page, a
      // wrong address that answers 200) is not our server: say so instead of failing on a cast later.
      if (unreadable) {
        throw ApiException(0, 'The answer could not be read. Check the server address.');
      }
      return json;
    }
    throw ApiException(res.statusCode, _errorText(json, res.statusCode));
  }

  String _errorText(dynamic json, int status) {
    if (json is Map) {
      final detail = json['detail'];
      if (detail is String) return detail;
      if (detail is List && detail.isNotEmpty) {
        final first = detail.first;
        if (first is Map && first['msg'] is String) return first['msg'] as String;
      }
    }
    return 'Something went wrong (error $status)';
  }

  // ------------------------------------------------------------ endpoints
  Future<void> loadMe() async {
    me = Me.fromJson(await _send('GET', '/api/me') as Map<String, dynamic>);
  }

  Future<List<Device>> devices() async {
    final list = await _send('GET', '/api/devices') as List;
    return list.map((e) => Device.fromJson(e as Map<String, dynamic>)).toList();
  }

  Future<Device> device(String id) async {
    return Device.fromJson(await _send('GET', '/api/devices/$id') as Map<String, dynamic>);
  }

  Future<void> valveOn(String id, int seconds) async {
    await _send('POST', '/api/devices/$id/valve',
        body: {'action': 'on', 'duration_sec': seconds});
  }

  Future<void> valveOff(String id) async {
    await _send('POST', '/api/devices/$id/valve', body: {'action': 'off'});
  }

  // ------------------------------------------------------------ notifications
  Future<void> registerPushToken(String token) async {
    await _send('POST', '/api/push-token', body: {'token': token});
  }

  Future<void> unregisterPushToken(String token) async {
    await _send('POST', '/api/push-token/unregister', body: {'token': token});
  }

  /// Only ever changes the signed-in user's own setting.
  Future<Device> setNotifications(String id, bool enabled) async {
    final data = await _send('PUT', '/api/devices/$id/notifications', body: {'enabled': enabled});
    return Device.fromJson(data as Map<String, dynamic>);
  }

  // ------------------------------------------------------------ admin
  Future<NewDevice> createDevice(String adminPassword, String name) async {
    final data = await _send('POST', '/api/devices',
        body: {'admin_password': adminPassword, 'name': name}, timeout: const Duration(seconds: 90)) as Map<String, dynamic>;
    return NewDevice(
      Device.fromJson(data),
      Credentials.fromJson(data['credentials'] as Map<String, dynamic>),
    );
  }

  /// [adminPassword] is the signed-in admin's OWN password (a stolen session alone must not cut a controller off).
  Future<Credentials> rotateDevicePassword(String id, String adminPassword) async {
    final data = await _send('POST', '/api/devices/$id/rotate-password',
        body: {'admin_password': adminPassword}, timeout: const Duration(seconds: 90));
    return Credentials.fromJson(data as Map<String, dynamic>);
  }

  Future<void> deleteDevice(String id, String adminPassword) async {
    await _send('DELETE', '/api/devices/$id',
        body: {'admin_password': adminPassword}, timeout: const Duration(seconds: 90));
  }

  /// Newest first. Pass the id of the last item you have to get the next, older page.
  Future<List<ActivityItem>> activity({int? before}) async {
    final q = before == null ? '' : '&before=$before';
    final list = await _send('GET', '/api/audit?limit=50$q') as List;
    return list.map((e) => ActivityItem.fromJson(e as Map<String, dynamic>)).toList();
  }

  Future<List<AppUser>> users() async {
    final list = await _send('GET', '/api/users') as List;
    return list.map((e) => AppUser.fromJson(e as Map<String, dynamic>)).toList();
  }

  /// [adminPassword] is the signed-in admin's OWN password (a stolen session alone must not plant an account).
  Future<AppUser> createUser(String adminPassword, String username, String password) async {
    final data = await _send('POST', '/api/users',
        body: {'admin_password': adminPassword, 'username': username, 'password': password});
    return AppUser.fromJson(data as Map<String, dynamic>);
  }

  Future<void> deleteUser(int id, String adminPassword) async {
    await _send('DELETE', '/api/users/$id', body: {'admin_password': adminPassword});
  }

  Future<void> setUserDevices(int id, String adminPassword, List<String> deviceIds) async {
    await _send('PUT', '/api/users/$id/devices',
        body: {'admin_password': adminPassword, 'device_ids': deviceIds});
  }

  /// [adminPassword] is the signed-in admin's OWN password: a stolen session alone cannot take over an account.
  Future<void> resetUserPassword(int id, String adminPassword, String newPassword) async {
    await _send('PUT', '/api/users/$id/password',
        body: {'admin_password': adminPassword, 'new_password': newPassword});
  }

  /// Changing your own password signs out your other devices; this one gets fresh tokens.
  bool _authChanging = false; // true while a password change replaces the tokens (see _doRefresh)

  Future<void> changePassword(String oldPassword, String newPassword) async {
    _authChanging = true;
    try {
      final data = await _send('POST', '/api/me/password',
          body: {'old_password': oldPassword, 'new_password': newPassword});
      await _storeTokens(data as Map<String, dynamic>);
    } finally {
      _authChanging = false;
    }
  }

  /// Send only what changes. Name, maxRunSec, maxDailySec and catchUp are admin-only on the server.
  Future<Device> saveConfig(String id,
      {String? name,
      int? maxRunSec,
      int? maxDailySec,
      bool? catchUp,
      List<Schedule>? schedules,
      int? baseVer,
      String? adminPassword}) async {
    final body = <String, dynamic>{
      // Only sent when a limit goes UP: the server then wants the admin's own password.
      if (adminPassword != null) 'admin_password': adminPassword,
      // The settings version the screen was showing: the server refuses the save (409) if someone
      // else changed the schedules since, instead of overwriting their change.
      if (schedules != null && baseVer != null) 'base_ver': baseVer,
      if (name != null) 'name': name,
      if (maxRunSec != null) 'max_run_sec': maxRunSec,
      if (maxDailySec != null) 'max_daily_sec': maxDailySec,
      if (catchUp != null) 'catch_up': catchUp,
      if (schedules != null) 'schedules': schedules.map((s) => s.toJson()).toList(),
    };
    try {
      final data = await _send('PUT', '/api/devices/$id/config', body: body);
      return Device.fromJson(data as Map<String, dynamic>);
    } on ApiException catch (e) {
      // An every-N-days schedule starts from "today" on THIS phone; a phone with a wrong date gets a raw range error.
      if (e.status == 422 && e.message.toLowerCase().contains('first day')) {
        throw ApiException(
            e.status, "${e.message}\nCheck that your phone's date and time are correct, then try again.");
      }
      rethrow;
    }
  }
}
