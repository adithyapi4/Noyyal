// Small text helpers shared by the screens.
import 'models.dart';

String two(int n) => n.toString().padLeft(2, '0');

/// 272 -> "04:32", 3725 -> "1:02:05"
String fmtClock(int sec) {
  final h = sec ~/ 3600;
  final m = (sec % 3600) ~/ 60;
  final s = sec % 60;
  return h > 0 ? '$h:${two(m)}:${two(s)}' : '${two(m)}:${two(s)}';
}

/// 600 -> "10 min", 3600 -> "1 h", 45 -> "45 s", 450 -> "7:30"
String fmtLength(int sec) {
  if (sec % 3600 == 0) return '${sec ~/ 3600} h';
  if (sec % 60 == 0) return '${sec ~/ 60} min';
  if (sec < 60) return '$sec s';
  return fmtClock(sec);
}

String fmtTime(int h, int m) => '${two(h)}:${two(m)}';

/// For text fields: 600 -> "10", 90 -> "1.5", 435 -> "7.25"
String fmtMinutes(int sec) {
  var t = (sec / 60).toStringAsFixed(2);
  t = t.replaceFirst(RegExp(r'0+$'), '');
  t = t.replaceFirst(RegExp(r'\.$'), '');
  return t;
}

/// For text fields: 10800 -> "3", 5400 -> "1.5"
String fmtHours(int sec) {
  var t = (sec / 3600).toStringAsFixed(2);
  t = t.replaceFirst(RegExp(r'0+$'), '');
  t = t.replaceFirst(RegExp(r'\.$'), '');
  return t;
}

const _dayNames = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']; // index = bit number

String daysSummary(int days) {
  if (days == 127) return 'Every day';
  if (days == 0) return 'No days selected';
  if (days == 62) return 'Weekdays'; // Mon-Fri = bits 1..5
  if (days == 65) return 'Weekends'; // Sat + Sun = bits 6 and 0
  const order = [1, 2, 3, 4, 5, 6, 0]; // show Monday first
  return [for (final bit in order) if ((days & (1 << bit)) != 0) _dayNames[bit]].join(', ');
}

const _weekdayShort = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']; // DateTime.weekday - 1
const _monthShort = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/// A local day number (days since 1970-01-01) as "Mon 7 Dec".
String fmtDay(int day) {
  final d = DateTime.utc(1970, 1, 1).add(Duration(days: day));
  return '${_weekdayShort[d.weekday - 1]} ${d.day} ${_monthShort[d.month - 1]}';
}

/// "Every other day", "Every 3 days"
String everyLabel(int n) => n == 2 ? 'Every other day' : 'Every $n days';

/// What the schedule list shows under the time: the weekdays, or the every-N-days rhythm.
String repeatSummary(Schedule s) =>
    s.every >= 2 ? '${everyLabel(s.every)} · from ${fmtDay(s.anchor)}' : daysSummary(s.days);

/// One-line status used on the systems list.
String statusLine(Device d) {
  final s = d.status;
  if (s.online == null) return 'Waiting for the system…';
  if (s.online == false) return 'Offline';
  if (s.isOn) return 'Watering · ${fmtClock(s.remainingSec)} left';
  return 'Off';
}
