// Plain data classes that mirror the backend's JSON.

class Me {
  Me({required this.id, required this.username, required this.isAdmin});

  final int id;
  final String username;
  final bool isAdmin;

  factory Me.fromJson(Map<String, dynamic> j) => Me(
        id: j['id'] as int,
        username: j['username'] as String,
        isAdmin: j['is_admin'] as bool,
      );
}

/// One watering schedule. [days] is a bitmask: bit 0 = Sunday ... bit 6 = Saturday.
/// When [every] is 2 or more the schedule runs every N days instead, counted from the local day number
/// [anchor] (days since 1970-01-01 in the system's timezone), and [days] is not used.
class Schedule {
  Schedule({
    required this.en,
    required this.days,
    required this.h,
    required this.m,
    required this.dur,
    this.every = 0,
    this.anchor = 0,
  });

  bool en;
  int days;
  int h;
  int m;
  int dur; // seconds
  int every; // 0 = the weekdays in [days]; 2..30 = every N days
  int anchor; // first day of an every-N-days schedule

  factory Schedule.fromJson(Map<String, dynamic> j) => Schedule(
        en: j['en'] as bool,
        days: j['days'] as int,
        h: j['h'] as int,
        m: j['m'] as int,
        dur: j['dur'] as int,
        every: (j['every'] as int?) ?? 0,
        anchor: (j['anchor'] as int?) ?? 0,
      );

  Map<String, dynamic> toJson() =>
      {'en': en, 'days': days, 'h': h, 'm': m, 'dur': dur, 'every': every, 'anchor': anchor};

  Schedule copy() =>
      Schedule(en: en, days: days, h: h, m: m, dur: dur, every: every, anchor: anchor);

  bool runsOn(int bit) => (days & (1 << bit)) != 0;
}

class DeviceConfig {
  DeviceConfig({
    required this.version,
    required this.maxRunSec,
    required this.tzMin,
    required this.schedules,
    this.catchUp = false,
    this.maxDailySec = 10800,
  });

  final int version;
  final int maxRunSec; // the "maximum water time"
  final int maxDailySec; // the most water in any 24 hours (3 h unless the admin changed it)
  final int tzMin;
  final List<Schedule> schedules;
  final bool catchUp; // after a restart, finish a schedule that is still within its window

  factory DeviceConfig.fromJson(Map<String, dynamic> j) => DeviceConfig(
        version: j['version'] as int,
        maxRunSec: j['max_run_sec'] as int,
        maxDailySec: (j['max_daily_sec'] as num?)?.toInt() ?? 10800,
        tzMin: j['tz_min'] as int,
        catchUp: (j['catch_up'] as bool?) ?? false,
        schedules: (j['schedules'] as List)
            .map((e) => Schedule.fromJson(e as Map<String, dynamic>))
            .toList(),
      );
}

class DeviceStatus {
  DeviceStatus({
    this.online,
    this.valve,
    this.source,
    this.remainingSec = 0,
    this.last,
    this.configApplied,
    this.rssi,
    this.fw,
    this.timeOk,
    this.dailyLeftSec,
  });

  final bool? online; // null = nothing heard from the system yet
  final String? valve; // "on" | "off"
  final String? source; // "manual" | "schedule"
  final int remainingSec;
  final String? last;
  final bool? configApplied;
  final int? rssi;
  final String? fw;
  final bool? timeOk;
  final int? dailyLeftSec; // water still allowed in the next 24 hours (null = not reported)

  bool get isOn => valve == 'on';

  factory DeviceStatus.fromJson(Map<String, dynamic> j) => DeviceStatus(
        online: j['online'] as bool?,
        valve: j['valve'] as String?,
        source: j['source'] as String?,
        remainingSec: (j['remaining_sec'] as num?)?.toInt() ?? 0,
        last: j['last'] as String?,
        configApplied: j['config_applied'] as bool?,
        rssi: (j['rssi'] as num?)?.toInt(),
        fw: j['fw'] as String?,
        timeOk: j['time_ok'] as bool?,
        dailyLeftSec: (j['daily_left_sec'] as num?)?.toInt(),
      );
}

/// The latest valve command and what the controller answered (so "sent" is not mistaken for "done").
class CommandInfo {
  CommandInfo({required this.status, required this.message});

  /// sent | confirmed | noop | rejected | no_response
  final String status;
  final String message;

  factory CommandInfo.fromJson(Map<String, dynamic> j) =>
      CommandInfo(status: j['status'] as String, message: j['message'] as String);
}

class Device {
  Device({
    required this.id,
    required this.name,
    required this.config,
    required this.status,
    this.notify = true,
    this.command,
  });

  final String id;
  final String name;
  final DeviceConfig config;
  final DeviceStatus status;

  /// This user's own switch for watering notifications (default on).
  final bool notify;

  /// The most recent valve command (shown for ten minutes), if any.
  final CommandInfo? command;

  factory Device.fromJson(Map<String, dynamic> j) => Device(
        id: j['id'] as String,
        name: j['name'] as String,
        config: DeviceConfig.fromJson(j['config'] as Map<String, dynamic>),
        status: DeviceStatus.fromJson(j['status'] as Map<String, dynamic>),
        notify: (j['notify'] as bool?) ?? true,
        command: j['command'] == null
            ? null
            : CommandInfo.fromJson(j['command'] as Map<String, dynamic>),
      );
}

/// One line of the activity log (admins only).
class ActivityItem {
  ActivityItem({required this.id, required this.ts, required this.kind, required this.text});

  final int id;
  final int ts; // seconds since 1970
  final String kind; // control | config | admin | security | system
  final String text;

  factory ActivityItem.fromJson(Map<String, dynamic> j) => ActivityItem(
        id: j['id'] as int,
        ts: j['ts'] as int,
        kind: j['kind'] as String,
        text: j['text'] as String,
      );
}

/// A user as the admin sees them. Admins see every system, so [deviceIds] is only
/// meaningful for regular users.
class AppUser {
  AppUser({
    required this.id,
    required this.username,
    required this.isAdmin,
    required this.deviceIds,
  });

  final int id;
  final String username;
  final bool isAdmin;
  final List<String> deviceIds;

  factory AppUser.fromJson(Map<String, dynamic> j) => AppUser(
        id: j['id'] as int,
        username: j['username'] as String,
        isAdmin: j['is_admin'] as bool,
        deviceIds: (j['device_ids'] as List).map((e) => e as String).toList(),
      );
}

/// The login a controller uses for the MQTT broker. The backend shows the password only once.
class Credentials {
  Credentials({required this.deviceId, required this.password});

  final String deviceId;
  final String password;

  factory Credentials.fromJson(Map<String, dynamic> j) => Credentials(
        deviceId: j['device_id'] as String,
        password: j['password'] as String,
      );
}

class NewDevice {
  NewDevice(this.device, this.credentials);

  final Device device;
  final Credentials credentials;
}
