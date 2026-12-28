/*
  Garden valve controller - Wemos/LOLIN D1 mini (ESP8266)

  - MQTT to the home server over the LAN, always encrypted with TLS on port 8883. The controller only
    talks to a broker that owns the public key in server_key.h (the sketch will not compile without it).
  - Schedules are stored on the device and run locally (needs NTP time).
  - MAX WATER TIME: every valve opening (manual or scheduled) is capped at
    cfg.maxRunSec. It starts at DEFAULT_MAX_RUN_SEC and can be changed remotely
    with the config message (field "maxRunSec"). It is saved to flash.
  - MAX WATER PER DAY: in any 24 hours the valve is open at most cfg.maxDailySec in total (default 3 h,
    config field "maxDailySec"). It is counted by the controller's own uptime, not by the clock, so a
    wrong or spoofed time cannot give extra water. A power cut starts a fresh 24 hours.

  MQTT topics (<id> = device ID, which is also the MQTT username):
    garden/<id>/cmd     in   {"cmd":"on","duration":600,"id":"a1b2c3d4","exp":1790000000}
                             | {"cmd":"off","id":"..."} | {"cmd":"status"}
                             | {"cmd":"ota","id":"...","exp":...,"pw":"<one-time password>","win":300}
                               opens a network-update window (see below)
                             "on" needs "exp" (unix time): a command that arrives after it is refused.
                             (the sender must NEVER publish this retained)
    garden/<id>/ack     out  answer to every command that has an id:
                             {"id":"a1b2c3d4","cmd":"on","ok":true,"reason":"","valve":"on"}
                             reason when ok=false: expired | no_time | already_on | bad | daily_limit | valve_on
    garden/<id>/config  in   retained:
                             {"ver":3,"maxRunSec":900,"maxDailySec":10800,"tzMin":330,
                              "schedules":[{"en":true,"days":127,"h":6,"m":0,"dur":600,"every":0,"anchor":0}, ...up to 3]}
                             days = bitmask, bit0=Sunday ... bit6=Saturday (127 = every day)
                             every = 0: run on the chosen weekdays. every = 2..30: run every N days instead
                             (days is then ignored), counted from "anchor" = the first day as days since
                             1970-01-01 in the controller's local time (tzMin). It never runs before that day.
                             ver must change whenever the config changes
    garden/<id>/state   out  retained JSON status
    garden/<id>/online  out  retained "online" / "offline" (last will)

  Network updates (OTA): closed by default. "noyyal-admin flash" asks the controller (over the encrypted
  MQTT link) to open a window of a few minutes with a one-time password, then uploads. The new firmware
  must be SIGNED with your private key: the public half is in sign_key.h. The first upload must be over USB.

  Libraries (Arduino IDE Library Manager):
    PubSubClient (Nick O'Leary), ArduinoJson v7 (Benoit Blanchon), WiFiManager (tzapu)
  Board: ESP8266 core, "LOLIN(WEMOS) D1 R2 & mini", Flash Size "4MB (FS:1MB OTA:~1019KB)"
*/

#include <ESP8266WiFi.h>
#include <PubSubClient.h>
#include <WiFiManager.h>
#include <ArduinoJson.h>
#include <LittleFS.h>
#include <time.h>
#include <ArduinoOTA.h>
#include <WiFiClientSecure.h>
#if __has_include("server_key.h")
#include "server_key.h"
#else
#error "server_key.h is missing. Copy server_key.example.h to server_key.h and paste the key printed by 'sudo garden-make-cert' (docs/01 step 3a)."
#endif
#if __has_include("sign_key.h")
#include "sign_key.h"
#else
#error "sign_key.h is missing. Copy sign_key.example.h to sign_key.h and paste your firmware PUBLIC key (docs/05 A1, docs/06 step 2b)."
#endif
#include <Updater.h>
#include <vector>

// ======================= VERSION AND LIMITS =======================
#define FW_VERSION "1.0.57"

// YOUR wiring and passwords live in device_config.h (copy device_config.example.h to device_config.h and edit it).
// That file is never part of an update, so a new version of this sketch can never put placeholder pins back.
// It defines: RELAY_PIN, RELAY_ON_LEVEL, RELAY_FLOAT_OFF, PORTAL_PIN, USE_SERVER_NTP, WIFI_CONNECT_TIMEOUT_SEC
// and SETUP_AP_PASSWORD.
#if __has_include("device_config.h")
#include "device_config.h"
#else
#error "device_config.h is missing. Copy device_config.example.h to device_config.h next to this sketch and edit it (docs/06)."
#endif

const uint32_t DEFAULT_MAX_RUN_SEC = 900;    // MAX WATER TIME used until the server sends one (15 min)
const uint32_t MIN_MAX_RUN_SEC     = 10;     // config values below this are rejected
const uint32_t HARD_CEILING_SEC    = 2UL * 3600UL;  // no single run may ever be longer: config values above this are rejected, whatever the server says
                                                     // (keep in sync with HARD_CEILING_SEC in Backend/logic.py)

const uint32_t DEFAULT_MAX_DAILY_SEC = 3UL * 3600UL;  // MAX WATER PER DAY used until the server sends one (3 h)
const uint32_t MIN_MAX_DAILY_SEC     = 60;            // config values outside 60 s .. 6 h are rejected, whatever the server says
const uint32_t MAX_MAX_DAILY_SEC     = 6UL * 3600UL;  // (keep in sync with MAX_MAX_DAILY_SEC in Backend/logic.py)
const uint32_t DAILY_WINDOW_SEC      = 86400;         // "per day" = any rolling 24 hours

const uint8_t  MAX_EVERY_DAYS      = 30;     // "every N days" schedules (keep in sync with MAX_EVERY in Backend/logic.py)
const int      DEFAULT_TZ_MIN      = 330;    // India (UTC+5:30); also changeable via config "tzMin"
const uint32_t HEARTBEAT_MS        = 30000;
const uint32_t BUDGET_SAVE_MS      = 600000UL;   // the daily-budget clock is saved to RTC memory this often
// ==========================================================

static_assert(sizeof(SIGN_PUBKEY) >= 200,    // a real RSA public key in PEM form is far longer (about 270 to 1700)
              "sign_key.h is empty or too short to be a public key. Create the firmware signing key pair (docs/05) and paste the whole public.key into sign_key.h.");
static_assert(sizeof(SETUP_AP_PASSWORD) >= 9 && sizeof(SETUP_AP_PASSWORD) <= 64,
              "Set SETUP_AP_PASSWORD (8 to 63 characters) in device_config.h");
static_assert(HARD_CEILING_SEC <= 65535UL,
              "HARD_CEILING_SEC does not fit the schedule's 16-bit duration: a longer run would silently wrap to a shorter one");
static_assert(RELAY_PIN != PORTAL_PIN,
              "RELAY_PIN and PORTAL_PIN must be different pins: the setup button's pull-up would drive the relay at every start");
static_assert(CONFIG_CHECKED == 1,
              "Open device_config.h, set your pins, relay level and passwords, then set CONFIG_CHECKED to 1");

struct Schedule {
  bool     en   = false;
  uint8_t  days = 0;
  uint8_t  every  = 0;   // 0 = weekdays in "days"; 2..30 = every N days from "anchor"
  uint16_t anchor = 0;   // first day of an every-N-days schedule: local days since 1970-01-01
  uint8_t  h    = 0;
  uint8_t  m    = 0;
  uint16_t dur  = 0;   // seconds
};

struct Config {
  uint32_t ver       = 0;
  uint32_t maxRunSec = DEFAULT_MAX_RUN_SEC;
  uint32_t maxDailySec = DEFAULT_MAX_DAILY_SEC;
  int      tzMin     = DEFAULT_TZ_MIN;
  bool     catchUp   = false;   // after a restart, finish a schedule whose window is still open
  Schedule s[3];
};

struct Settings {
  char server[40] = "";
  char devId[24]  = "";
  char pass[40]   = "";
};

Config   cfg;
Settings settings;
bool     shouldSaveSettings = false;
// What is on flash. The state report names this version, not the one that is only in memory: the app shows a
// configuration as "applied" only once it has been saved (the valve follows the new one at once either way).
uint32_t cfgSavedVer        = 0;
bool     cfgSavePending     = false;     // a save failed: loop() tries again every minute
bool     settingsSavePending = false;

// MQTT is always TLS on this port. The broker has no unencrypted listener for controllers.
const uint16_t MQTT_PORT = 8883;
static_assert(sizeof(SERVER_PUBKEY) >= 150,   // an EC P-256 public key in PEM form is about 178 characters
              "server_key.h is empty or too short to be a public key. Run 'sudo garden-make-cert' on the server and save its output as server_key.h.");

BearSSL::WiFiClientSecure secureClient;        // pinned to the broker's public key
BearSSL::PublicKey*       serverKey = nullptr;
bool         tlsBroken = false;                // the key in server_key.h cannot be read: never connect
PubSubClient mqtt;
String tCmd, tCfg, tState, tOnline, tAck;

// ---- valve state ----
bool         valveOn    = false;
uint32_t     openedAt   = 0;      // millis() when opened
uint32_t     reqDurSec  = 0;      // requested duration (capped by cfg.maxRunSec at all times)
const char*  valveSrc   = "none";
const char*  lastReason = "boot";

// ------------------------------------------------------------
// Relay / valve
// ------------------------------------------------------------
bool cfgFromBroker = false;   // the broker has delivered its (retained) settings at least once since boot
const uint32_t CONFIG_WAIT_MS = 20000;   // how long schedules wait for that after the clock is valid (offline: they go on)
uint32_t skipCount = 0;    // schedules / catch-ups that did NOT start since boot (reported, so the history can say so)
char skipWhy[16] = "";     // the reason of the last one: busy, daily_limit, already_started
static void noteSkip(const char *why) { skipCount++; strlcpy(skipWhy, why, sizeof(skipWhy)); Serial.printf("Skipped: %s\n", why); }
uint32_t relayOps = 0;    // how many times THIS firmware changed the relay output since boot (reported in the state)

void relayOff() {
  relayOps++;
#if RELAY_FLOAT_OFF
  pinMode(RELAY_PIN, INPUT);
#else
  digitalWrite(RELAY_PIN, !RELAY_ON_LEVEL);
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, !RELAY_ON_LEVEL);
#endif
}

void relayWrite(bool on) {
  if (!on) { relayOff(); return; }
  relayOps++;
  digitalWrite(RELAY_PIN, RELAY_ON_LEVEL);
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, RELAY_ON_LEVEL);
}

bool timeOk() { return time(nullptr) > 1700000000; }

uint32_t effDurSec() { return reqDurSec < cfg.maxRunSec ? reqDurSec : cfg.maxRunSec; }

// ---- daily water limit: at most cfg.maxDailySec of watering in any 24 hours -------------------
// Counted from the controller's uptime (not the clock), so a spoofed or wrong time cannot add water.
uint32_t uptimeBase = 0;                     // where the counter below starts after a software reset (see budgetRestore)
uint32_t uptimeSec() {                       // seconds of running time, survives millis() rollover
  static uint32_t lastMs = 0, rolls = 0;
  uint32_t ms = millis();
  if (ms < lastMs) rolls++;
  lastMs = ms;
  return uptimeBase + (uint32_t)((((uint64_t)rolls << 32) | ms) / 1000ULL);
}

struct Run { uint32_t endS; uint32_t dur; };  // a finished run: when it ended (uptime s) and how long it lasted
const uint8_t MAX_RUNS = 29;                 // runs kept for the daily budget (more than any schedule makes in 24 h)
Run     runs[MAX_RUNS];
uint8_t nRuns = 0;

// ---- the daily budget survives a software reset -------------------------------------------
// The ESP8266 keeps its RTC user memory through crashes, watchdog resets, the reset button and update
// reboots (not through a power cut). Without this a crash or brownout loop started every boot with an
// empty budget. Time while the board is down counts as zero, so the budget is never too generous.
const uint32_t RTC_MAGIC = 0x4E594C33;       // "NYL3" (the layout changed in 1.0.30: an older copy is ignored once)
const uint32_t RTC_BLOCK = 32;               // first 4-byte block of the budget (the user area has 128; blocks 0-31 are left
                                             // free because the update bootloader (eboot) keeps its command at the start)
uint32_t pendingSec = 0;                     // > 0 while the valve is open: the planned length of that run

struct RtcBudget { uint32_t magic, crc, base, pending, n; Run runs[MAX_RUNS]; };
// The update bootloader (eboot) writes its command at the START of the RTC user area (blocks 0 to 31): a successful
// network update overwrote the old budget at block 0 and the daily count started from zero. The budget therefore sits
// in blocks 32 to 94, and the Wi-Fi retry marker in the last block (127). (1.0.54: not yet tried on a board.)
static_assert(RTC_BLOCK + (sizeof(RtcBudget) + 3) / 4 <= 127, "RtcBudget must end before the Wi-Fi retry marker (block 127)");

// (No custom type in the signature: the Arduino IDE puts the prototypes of all functions above every struct.)
uint32_t rtcCrc(const uint8_t *p, size_t n) {
  uint32_t c = 0xFFFFFFFFUL;
  for (size_t i = 0; i < n; i++) {
    c ^= p[i];
    for (uint8_t k = 0; k < 8; k++) c = (c >> 1) ^ ((c & 1) ? 0xEDB88320UL : 0UL);
  }
  return ~c;
}

void budgetSave() {
  RtcBudget b;
  memset(&b, 0, sizeof(b));
  b.magic   = RTC_MAGIC;
  b.base    = uptimeSec();
  b.pending = pendingSec;
  b.n       = nRuns;
  memcpy(b.runs, runs, sizeof(runs));
  b.crc     = rtcCrc((const uint8_t *)&b + 8, sizeof(b) - 8);   // everything after magic and crc
  ESP.rtcUserMemoryWrite(RTC_BLOCK, (uint32_t *)&b, sizeof(b));
}

void recordRun(uint32_t dur) {
  if (dur == 0) return;
  uint32_t nowS = uptimeSec();
  uint8_t k = 0;                             // forget runs that ended more than 24 h ago
  for (uint8_t i = 0; i < nRuns; i++)
    if (nowS - runs[i].endS < DAILY_WINDOW_SEC) runs[k++] = runs[i];
  nRuns = k;
  if (nRuns == MAX_RUNS) {                         // full: merge the two oldest (counts a little too much, never too little)
    runs[1].dur += runs[0].dur;
    for (uint8_t i = 1; i < nRuns; i++) runs[i - 1] = runs[i];
    nRuns--;
  }
  runs[nRuns++] = { nowS, dur };
  budgetSave();
}

void budgetRestore() {
  RtcBudget b;
  if (!ESP.rtcUserMemoryRead(RTC_BLOCK, (uint32_t *)&b, sizeof(b))) return;
  if (b.magic != RTC_MAGIC || b.crc != rtcCrc((const uint8_t *)&b + 8, sizeof(b) - 8) || b.n > MAX_RUNS || b.pending > HARD_CEILING_SEC) return;
  for (uint32_t i = 0; i < b.n; i++)
    if (b.runs[i].endS > b.base) return;                 // not something we wrote
  uptimeBase = b.base;                                   // carry on the same clock
  nRuns = (uint8_t)b.n;
  memcpy(runs, b.runs, sizeof(runs));
  Serial.printf("Daily budget restored after a reset: %u run(s)\n", (unsigned)nRuns);
  if (b.pending > 0) {                                   // the valve was open when it reset: count the whole plan
    Serial.printf("The valve was open at the reset: counting %u s\n", (unsigned)b.pending);
    recordRun(b.pending);
  }
}

uint32_t usedSec() {                         // watering seconds in the last 24 h, including the run in progress
  uint32_t nowS = uptimeSec(), sum = 0;
  for (uint8_t i = 0; i < nRuns; i++)
    if (nowS - runs[i].endS < DAILY_WINDOW_SEC) sum += runs[i].dur;
  if (valveOn) sum += (millis() - openedAt) / 1000;
  return sum;
}

uint32_t budgetLeftSec() {
  uint32_t u = usedSec();
  return u >= cfg.maxDailySec ? 0 : cfg.maxDailySec - u;
}

uint32_t remainingSec() {
  if (!valveOn) return 0;
  uint32_t elapsed = (millis() - openedAt) / 1000;
  uint32_t d = effDurSec();
  uint32_t left = elapsed >= d ? 0 : d - elapsed;
  uint32_t b = budgetLeftSec();
  return left < b ? left : b;
}

// Why the last restart happened, in a few characters (the state report and the serial log use it).
const char* resetReasonText() {
  switch (ESP.getResetInfoPtr()->reason) {
    case REASON_DEFAULT_RST:      return "power_on";
    case REASON_WDT_RST:          return "hw_watchdog";
    case REASON_EXCEPTION_RST:    return "exception";
    case REASON_SOFT_WDT_RST:     return "soft_watchdog";
    case REASON_SOFT_RESTART:     return "restart";
    case REASON_DEEP_SLEEP_AWAKE: return "deep_sleep";
    case REASON_EXT_SYS_RST:      return "reset_pin";
    default:                      return "other";
  }
}

void publishState() {
  if (!mqtt.connected()) return;
  JsonDocument d;
  d["valve"]        = valveOn ? "on" : "off";
  d["src"]          = valveOn ? valveSrc : "none";
  d["remainingSec"] = remainingSec();
  d["last"]         = lastReason;
  d["maxRunSec"]    = cfg.maxRunSec;
  d["dailyLeftSec"] = budgetLeftSec();
  d["cfgVer"]       = cfgSavedVer;
  d["timeOk"]       = timeOk();
  if (timeOk()) d["ts"] = (uint32_t)time(nullptr);
  d["rssi"]         = WiFi.RSSI();
  d["ip"]           = WiFi.localIP().toString();
  d["uptime"]       = millis() / 1000;
  d["skips"]        = skipCount;
  if (skipCount) d["skipWhy"] = skipWhy;
  d["relayOps"]     = relayOps;                      // if the relay clicks while this stands still, it is not the firmware
  d["rst"]          = resetReasonText();             // why the last restart happened
  d["fw"]           = FW_VERSION;
  d["heap"]         = ESP.getFreeHeap();            // watch these for a week: a slow fall means a leak (docs/08)
  d["maxBlock"]     = ESP.getMaxFreeBlockSize();
  char buf[640];
  size_t n = serializeJson(d, buf, sizeof(buf));
  mqtt.publish(tState.c_str(), (const uint8_t*)buf, n, true);
}

// A manual Start right after a close is refused for this long: nobody waters for a second, and cycling the
// relay and the valve that fast is only wear, water hammer and noise. (Schedules are exempt: they start at a fixed minute.)
const uint32_t MIN_OFF_MS = 10000;
uint32_t lastCloseMs = 0;
bool     closedOnce  = false;

// Returns false (valve stays closed) when the daily limit has no useful time left.
bool openValve(uint32_t durSec, const char* source) {
  // Anything above the max water time is capped to it. 0 is NOT "the maximum": a run with no length is refused
  // (every caller passes a real length; a deleted or disabled schedule must never water for hours).
  if (durSec == 0) {
    Serial.printf("Valve NOT opened (%s): no duration\n", source);
    return false;
  }
  if (durSec > cfg.maxRunSec) durSec = cfg.maxRunSec;
  uint32_t left = budgetLeftSec();           // and never more than what is left of today's limit
  if (left < MIN_MAX_RUN_SEC) {
    lastReason = "daily_limit";
    Serial.printf("Valve NOT opened (%s): daily limit reached\n", source);
    publishState();
    return false;
  }
  if (durSec > left) durSec = left;
  reqDurSec = durSec;
  openedAt  = millis();
  valveSrc  = source;
  valveOn   = true;
  pendingSec = durSec;                       // if the board resets now, the budget still counts this run
  budgetSave();
  relayWrite(true);
  Serial.printf("Valve ON for %u s (%s)\n", durSec, source);
  publishState();
  return true;
}

void closeValve(const char* why) {
  relayWrite(false);
  if (valveOn) {
    lastCloseMs = millis();
    closedOnce  = true;
    pendingSec = 0;
    recordRun((millis() - openedAt + 999) / 1000);
    budgetSave();                            // also when the run was 0 s long: clears the "open" mark
  }
  valveOn    = false;
  lastReason = why;
  Serial.printf("Valve OFF (%s)\n", why);
  publishState();
}

// ------------------------------------------------------------
// Flash storage
// ------------------------------------------------------------
// Read a JSON file; if it is missing or unreadable (a power cut at the wrong moment), use the previous copy (.bak).
bool readJsonFile(const char* path, JsonDocument& d) {
  File f = LittleFS.open(path, "r");
  if (!f) return false;
  DeserializationError e = deserializeJson(d, f);
  f.close();
  return !e;
}

bool readJsonFileOrBak(const char* path, JsonDocument& d) {
  if (readJsonFile(path, d)) return true;
  String bak = String(path) + ".bak";
  d.clear();
  if (!readJsonFile(bak.c_str(), d)) { d.clear(); return false; }
  Serial.printf("%s was missing or unreadable: using the previous copy\n", path);
  return true;
}

void loadSettings() {
  JsonDocument d;
  if (!readJsonFileOrBak("/settings.json", d)) return;
  strlcpy(settings.server, d["server"] | "",  sizeof(settings.server));
  strlcpy(settings.devId,  d["devId"]  | "",  sizeof(settings.devId));
  strlcpy(settings.pass,   d["pass"]   | "",  sizeof(settings.pass));
}

// Write a JSON file so that a power cut in the middle cannot leave half a file: write a temporary
// file first, then rename it over the real one (LittleFS replaces the old file in one step). Where a rename
// refuses to replace, the old file is moved aside to .bak first and put back if the new one cannot be placed,
// so there is never a moment without a complete copy. Returns false if nothing new was committed.
bool writeJsonFile(const char* path, JsonDocument& d) {
  String tmp = String(path) + ".tmp";
  String bak = String(path) + ".bak";
  File f = LittleFS.open(tmp, "w");
  if (!f) return false;
  size_t n = serializeJson(d, f);
  f.close();
  if (n == 0 || n != measureJson(d)) { LittleFS.remove(tmp); return false; }     // nothing written, or the disk is full
  if (LittleFS.rename(tmp, path)) return true;
  LittleFS.remove(bak);
  bool moved = LittleFS.rename(path, bak);
  if (LittleFS.rename(tmp, path)) { LittleFS.remove(bak); return true; }
  if (moved) LittleFS.rename(bak, path);                                          // put the old one back
  LittleFS.remove(tmp);
  return false;
}

bool saveSettings() {
  JsonDocument d;
  d["server"] = settings.server;
  d["devId"]  = settings.devId;
  d["pass"]   = settings.pass;
  bool ok = writeJsonFile("/settings.json", d);
  settingsSavePending = !ok;
  if (!ok) Serial.println("Could not save the settings; will try again in a minute");
  return ok;
}

// A field that is present must have the right type and be in range. A wrong type (a string, a float, a negative number
// for an unsigned value) is a rejection, never silently "the old value". A missing field keeps the current value.
bool numField(JsonVariantConst v, int64_t lo, int64_t hi, int64_t &out) {
  if (v.isNull()) return true;                                   // absent: keep what is stored
  if (v.is<int64_t>()) {
    int64_t x = v.as<int64_t>();
    if (x >= lo && x <= hi) { out = x; return true; }
  }
  return false;
}

// "ver" is optional (a config without one is always accepted, as before), but a version that is present
// must be a valid unsigned 32-bit number: anything else used to read as 0, which means "always accepted".
bool versionField(JsonVariantConst d, uint32_t &ver) {
  JsonVariantConst v = d["ver"];
  ver = 0;
  if (v.isNull()) return true;
  if (!v.is<uint32_t>()) return false;
  ver = v.as<uint32_t>();
  return true;
}

// Applies a config JSON onto cfg, field by field, rejecting wrong types and out-of-range values.
void applyConfigJson(JsonVariantConst d) {
  uint32_t newVer = 0;                       // a version of 0 never lowers the stored one (versions only go up)
  bool allValid = versionField(d, newVer);   // the version is taken over only if nothing had to be rejected
  if (!allValid) Serial.println("Config version is not a valid number, ignored");

  int64_t v = 0;
  v = cfg.maxRunSec;
  if (numField(d["maxRunSec"], MIN_MAX_RUN_SEC, HARD_CEILING_SEC, v)) cfg.maxRunSec = (uint32_t)v;
  else { allValid = false; Serial.println("maxRunSec wrong or out of range, ignored"); }

  v = cfg.maxDailySec;
  if (numField(d["maxDailySec"], MIN_MAX_DAILY_SEC, MAX_MAX_DAILY_SEC, v)) cfg.maxDailySec = (uint32_t)v;
  else { allValid = false; Serial.println("maxDailySec wrong or out of range, ignored"); }

  v = cfg.tzMin;
  if (numField(d["tzMin"], -720, 840, v)) cfg.tzMin = (int)v;
  else { allValid = false; Serial.println("tzMin wrong or out of range, ignored"); }

  if (!d["catchUp"].isNull()) {
    if (d["catchUp"].is<bool>()) cfg.catchUp = d["catchUp"].as<bool>();
    else { allValid = false; Serial.println("catchUp is not true/false, ignored"); }
  }

  JsonArrayConst arr = d["schedules"];
  if (!d["schedules"].isNull() && arr.isNull()) {     // present but not a list: nothing is changed, and it is not "applied"
    allValid = false;
    Serial.println("schedules is not a list, ignored");
  }
  if (!arr.isNull()) {
    for (int i = 0; i < 3; i++) cfg.s[i] = Schedule();
    int i = 0;
    for (JsonObjectConst o : arr) {
      if (i >= 3) { allValid = false; Serial.println("More than 3 schedules: the rest are ignored"); break; }
      Schedule &s = cfg.s[i++];
      if (o.isNull()) {                      // an entry that is not an object: a disabled schedule, and not "applied"
        s = Schedule();
        allValid = false;
        Serial.println("Schedule entry is not an object, disabled");
        continue;
      }
      // The same limits the server enforces. A schedule with any wrong field is disabled (better no watering
      // than watering at a time nobody asked for) and the settings version stays as it was.
      bool fieldsOk = true;
      int64_t days = 0, h = 0, m = 0, dur = 0, every = 0, anchor = 0;
      fieldsOk &= numField(o["days"], 0, 127, days);
      fieldsOk &= numField(o["h"], 0, 23, h);
      fieldsOk &= numField(o["m"], 0, 59, m);
      fieldsOk &= numField(o["dur"], 0, (int64_t)HARD_CEILING_SEC, dur);
      fieldsOk &= numField(o["every"], 0, 65535, every);
      fieldsOk &= numField(o["anchor"], 0, 65535, anchor);
      if (!o["en"].isNull() && !o["en"].is<bool>()) fieldsOk = false;
      s.en   = o["en"] | false;
      s.days = (uint8_t)days;
      if (!fieldsOk) {
        s = Schedule();                      // all defaults, disabled
        allValid = false;
        Serial.println("Schedule with a wrong or out-of-range field disabled");
        continue;
      }
      if (every >= 2 && every <= MAX_EVERY_DAYS && anchor >= 1 && anchor <= 65535) {
        s.every  = (uint8_t)every;
        s.anchor = (uint16_t)anchor;
      } else if (every != 0) {
        s.en = false;                        // an interval we cannot trust: better no watering than every day
        allValid = false;
        Serial.println("Schedule with an invalid interval disabled");
      }
      s.h    = (uint8_t)h;
      s.m    = (uint8_t)m;
      s.dur  = (uint16_t)dur;
    }
  }
  // Reported as applied (and kept) only when every part was accepted: the app then never says "applied"
  // while an old limit is still in force. (A rejected part leaves the old version, so the app shows "not applied".)
  if (newVer && allValid) cfg.ver = newVer;
  else if (newVer) Serial.println("Settings not fully accepted: the version stays as it was");
}

bool saveConfig() {
  JsonDocument d;
  d["ver"]       = cfg.ver;
  d["maxRunSec"] = cfg.maxRunSec;
  d["maxDailySec"] = cfg.maxDailySec;
  d["tzMin"]     = cfg.tzMin;
  d["catchUp"]   = cfg.catchUp;
  JsonArray a = d["schedules"].to<JsonArray>();
  for (int i = 0; i < 3; i++) {
    JsonObject o = a.add<JsonObject>();
    o["en"]   = cfg.s[i].en;
    o["days"] = cfg.s[i].days;
    o["every"]  = cfg.s[i].every;
    o["anchor"] = cfg.s[i].anchor;
    o["h"]    = cfg.s[i].h;
    o["m"]    = cfg.s[i].m;
    o["dur"]  = cfg.s[i].dur;
  }
  bool ok = writeJsonFile("/config.json", d);
  cfgSavePending = !ok;
  if (ok) cfgSavedVer = cfg.ver;
  else Serial.println("Could not save the configuration; the valve follows it, but it is not reported as applied until it is saved. Trying again in a minute");
  return ok;
}

void loadConfig() {
  JsonDocument d;
  if (!readJsonFileOrBak("/config.json", d)) return;
  applyConfigJson(d);
  cfgSavedVer = cfg.ver;                    // this is what is on flash
}

// ------------------------------------------------------------
// MQTT
// ------------------------------------------------------------
bool startOtaWindow(const char* password, uint32_t seconds);   // defined with the network-update code below
extern bool otaKeyBroken, otaStarted;                          // defined there too

// Tell the server what happened to a command (only when it carried an id).
void publishAck(const char* id, const char* cmd, bool ok, const char* reason) {
  if (!id || !*id || !mqtt.connected()) return;
  JsonDocument a;
  a["id"]     = id;
  a["cmd"]    = cmd;
  a["ok"]     = ok;
  a["reason"] = reason;
  a["valve"]  = valveOn ? "on" : "off";
  char buf[200];
  size_t n = serializeJson(a, buf, sizeof(buf));
  mqtt.publish(tAck.c_str(), (const uint8_t*)buf, n, false);
}

// Replay protection: the last ids of Start / network-update commands. A command whose id was already
// seen is ignored (no answer: the answer to the first copy was already sent), so a repeated message
// cannot open the valve again after it was stopped. Kept in RAM; a command is valid for 60 s only.
static const uint8_t SEEN_IDS = 16;
static char seenIds[SEEN_IDS][17];
static uint8_t seenNext = 0;

static bool idLooksValid(const char* id) {
  size_t n = strlen(id);
  if (n < 1 || n > 16) return false;
  for (size_t i = 0; i < n; i++) if (!isalnum((unsigned char)id[i])) return false;
  return true;
}

static bool alreadySeen(const char* id) {
  for (uint8_t i = 0; i < SEEN_IDS; i++) if (!strcmp(seenIds[i], id)) return true;
  return false;
}

static void rememberId(const char* id) {
  strncpy(seenIds[seenNext], id, 16);
  seenIds[seenNext][16] = 0;
  seenNext = (seenNext + 1) % SEEN_IDS;
}

// A schedule that came due while the valve was open and is waiting for it to close (-1 = none). At file scope so
// that Stop can cancel it: otherwise the valve reopened right after a Stop.
static int8_t   waitIdx = -1;
static uint32_t waitSince = 0;
static Schedule waited;                  // a copy of the schedule that is waiting: a new config must not swap another into its slot

void handleCmd(JsonDocument &d) {
  const char* c  = d["cmd"] | "";
  const char* id = d["id"]  | "";
  if (strlen(id) > 16) id = "";                       // ignore absurd ids
  if (!strcmp(c, "on") || !strcmp(c, "ota")) {
    // Start and network-update commands must carry a proper id, and each id works once.
    if (!idLooksValid(id)) { publishAck("", c, false, "bad"); return; }
    if (alreadySeen(id)) { Serial.println("Command ignored: id already seen"); return; }
    rememberId(id);
  }
  if (!strcmp(c, "on")) {
    // 1. A start command must say until when it is valid, and must not be late. This stops an
    //    old or delayed message from opening the valve. (No clock yet = refuse: fail safe.)
    uint32_t exp = d["exp"] | 0u;
    if (exp == 0) { publishAck(id, c, false, "bad"); return; }
    if (!timeOk()) { publishAck(id, c, false, "no_time"); return; }
    if ((uint32_t)time(nullptr) > exp) {
      Serial.println("ON ignored: command expired");
      publishAck(id, c, false, "expired");
      return;
    }
    // A command is only ever valid for a few seconds. One that claims to be valid much longer is not from
    // this backend (and a copy of it replayed after a reboot, when the list of seen ids is empty, would work).
    if (exp > (uint32_t)time(nullptr) + 120) { publishAck(id, c, false, "bad"); return; }
    // 2. While the valve is open, a new "on" is ignored. Otherwise repeated commands would keep
    //    resetting the timer and the valve could stay open for ever. Send "off" first to restart.
    if (valveOn) {
      Serial.println("ON ignored: valve already open");
      publishState();
      publishAck(id, c, false, "already_on");
      return;
    }
    uint32_t dur = d["duration"] | 0u;
    if (dur == 0) {                           // a Start must say how long; never guess "the maximum"
      publishAck(id, c, false, "bad");
      return;
    }
    if (dur < MIN_MAX_RUN_SEC) { publishAck(id, c, false, "too_short"); return; }
    if (closedOnce && millis() - lastCloseMs < MIN_OFF_MS) { publishAck(id, c, false, "too_soon"); return; }
    if (!openValve(dur, "manual")) {
      publishAck(id, c, false, "daily_limit");
      return;
    }
    publishAck(id, c, true, "");
  } else if (!strcmp(c, "ota")) {
    // Opens a short network-update window. Only the backend can send this (broker ACL), over TLS.
    uint32_t exp = d["exp"] | 0u;
    const char* pw = d["pw"] | "";
    uint32_t win = d["win"] | 300u;
    if (exp == 0 || strlen(pw) < 16 || strlen(pw) > 40) { publishAck(id, c, false, "bad"); return; }
    if (!timeOk()) { publishAck(id, c, false, "no_time"); return; }
    if ((uint32_t)time(nullptr) > exp) { publishAck(id, c, false, "expired"); return; }
    if (exp > (uint32_t)time(nullptr) + 120) { publishAck(id, c, false, "bad"); return; }   // see "on"
    if (valveOn) { publishAck(id, c, false, "valve_on"); return; }
    if (win < 60) win = 60;
    if (win > 600) win = 600;
    if (otaKeyBroken) { publishAck(id, c, false, "no_key"); return; }     // sign_key.h unreadable: USB only
    bool used = otaStarted;                                              // a window was already used since start-up
    bool opened = startOtaWindow(pw, win);
    publishAck(id, c, opened, opened ? "" : (used ? "restarting" : "bad"));
  } else if (!strcmp(c, "off")) {
    bool was = valveOn;
    waitIdx = -1;                         // a schedule that was waiting for the valve must not open it again after this Stop
    if (valveOn) closeValve("manual_off");
    else publishState();
    publishAck(id, c, true, was ? "" : "already_off");
  } else if (!strcmp(c, "status")) {
    publishState();
  }
}

void handleConfig(JsonDocument &d) {
  cfgFromBroker = true;                      // (1.0.57) schedules and catch-up may now use the settings
  uint32_t ver = 0;
  if (!versionField(d, ver)) { Serial.println("Config with an invalid version ignored"); return; }
  // Versions only go up (the backend bases them on the clock): the same one is already applied,
  // and an older one must never replace a newer one. Version 0 (no version) is always accepted.
  if (ver != 0 && ver <= cfg.ver) return;
  // A version that was only partly accepted never advances cfg.ver, and the broker hands the retained config over
  // again at every reconnect. Look at each such version once per boot, not again (and rewrite flash again) each time.
  static uint32_t rejectedVer = 0;
  if (ver != 0 && ver == rejectedVer) return;
  applyConfigJson(d);
  rejectedVer = (ver != 0 && cfg.ver < ver) ? ver : 0;
  bool saved = saveConfig();
  Serial.printf("Config v%u applied%s (maxRunSec=%u)\n", cfg.ver, saved ? "" : " but NOT saved", cfg.maxRunSec);
  publishState();
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  JsonDocument d;
  if (deserializeJson(d, payload, len)) return;
  String t(topic);
  if (t == tCmd) handleCmd(d);
  else if (t == tCfg) handleConfig(d);
}

void mqttConnect() {
  static uint32_t lastTry = 0;
  static bool firstTry = true;
  if (!firstTry && millis() - lastTry < 5000) return;
  firstTry = false;
  lastTry = millis();
  if (tlsBroken) {
    Serial.println("MQTT blocked: server_key.h holds a key that cannot be read.");
    return;
  }

  // username = device ID, so the broker ACL (mosquitto-acl: it may only write its own state/ack/online
  // and read its own cmd/config) confines this device to its own topics
  bool ok = mqtt.connect(settings.devId, settings.devId, settings.pass,
                         tOnline.c_str(), 0, true, "offline");
  if (ok) {
    Serial.println("MQTT connected (TLS)");
    mqtt.publish(tOnline.c_str(), "online", true);
    mqtt.subscribe(tCmd.c_str());
    mqtt.subscribe(tCfg.c_str());
    publishState();
  } else {
    char sslMsg[80] = "";
    int sslErr = secureClient.getLastSSLError(sslMsg, sizeof(sslMsg));
    if (sslErr) Serial.printf("TLS error %d: %s\n", sslErr, sslMsg);
    Serial.printf("MQTT connect failed, rc=%d\n", mqtt.state());
  }
}

// ------------------------------------------------------------
// Schedules
// ------------------------------------------------------------
// Once per boot, as soon as the clock is valid: if a schedule's window (start .. start+duration)
// is open right now, water for the time that is left. Looks back one day so windows that
// cross midnight work. Never longer than the maximum water time (openValve caps it).
// Does this schedule run on that local day? 'day' = whole days since 1970-01-01 in local time
// (1 January 1970 was a Thursday, weekday 4 with Sunday = 0).
bool runsOnDay(const Schedule &s, int32_t day) {
  if (s.every >= 2) return day >= (int32_t)s.anchor && ((day - (int32_t)s.anchor) % s.every) == 0;
  return (s.days & (1 << ((day + 4) % 7))) != 0;
}

void catchUpOnce(time_t local) {
  struct tm t;
  gmtime_r(&local, &t);
  int32_t nowSec = t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec;
  int32_t best = 0;
  for (int i = 0; i < 3; i++) {
    Schedule &s = cfg.s[i];
    if (!s.en || s.dur == 0) continue;
    for (int back = 0; back <= 1; back++) {
      if (!runsOnDay(s, (int32_t)(local / 86400) - back)) continue;
      int32_t elapsed = back * 86400 + nowSec - (s.h * 3600 + s.m * 60);
      if (elapsed < 0 || elapsed >= (int32_t)s.dur) continue;
      int32_t left = (int32_t)s.dur - elapsed;
      if (left > best) best = left;
    }
  }
  if (best >= 10 && !valveOn) {
    Serial.printf("Catch-up: missed schedule still open, watering %d s\n", (int)best);
    if (!openValve((uint32_t)best, "catchup")) noteSkip("daily_limit");
  }
}

const uint32_t SCHEDULE_WAIT_MS = 10000;   // how long a due schedule waits for the valve to close

void checkSchedules() {
  static uint32_t lastKey = 0;
  static bool catchUpDone = false;
  if (!timeOk()) return;
  // (1.0.57) Right after power-on the settings in flash may be older than the broker's: a schedule that was switched
  // off while the controller was off must not water once. Wait for the broker's settings, at most CONFIG_WAIT_MS after
  // the clock became valid (so a controller without a broker still works). The minute is handled as usual afterwards.
  static uint32_t clockSince = 0;
  if (!clockSince) clockSince = millis() | 1;
  if (!cfgFromBroker && millis() - clockSince < CONFIG_WAIT_MS) return;
  time_t local = time(nullptr) + (time_t)cfg.tzMin * 60;
  if (!catchUpDone) {
    catchUpDone = true;                      // only the first time the clock is valid after boot
    if (cfg.catchUp) {
      catchUpOnce(local);
      lastKey = (uint32_t)(local / 60);      // the minute we woke up in is now handled either way (no second start)
    }
    // The record of which schedule already ran this minute is lost in a restart (and so is the daily
    // budget). A controller that crashed at 06:00:20 and is back at 06:00:40 must not start the 06:00
    // schedule again from nothing: treat the minute it wakes up in as already handled. (With "catch up
    // after a restart" on, catchUpOnce above has just decided about a still-open schedule instead.)
    else lastKey = (uint32_t)(local / 60);
  }
  static uint32_t firedKey[3] = {0, 0, 0};   // the minute each schedule last started
  // A schedule that came due while the valve was still open (the run before it ends in the same second) waits here
  // for up to SCHEDULE_WAIT_MS and starts as soon as the valve is closed. Past that it is dropped, as before.
  if (waitIdx >= 0) {
    if (!valveOn) {
      // The schedule may have been changed or switched off while it waited: use what it is NOW, or nothing.
      const Schedule &n = cfg.s[waitIdx];
      bool stillDue = n.en && n.dur > 0 && n.h == waited.h && n.m == waited.m && n.days == waited.days &&
                      n.every == waited.every && n.anchor == waited.anchor && n.dur == waited.dur;
      uint16_t d = n.dur;
      waitIdx = -1;
      if (!stillDue) Serial.println("Waiting schedule was changed or switched off: not started");
      else if (!openValve(d, "schedule")) noteSkip("daily_limit");
    } else if (millis() - waitSince >= SCHEDULE_WAIT_MS) {
      waitIdx = -1;
      noteSkip("busy");
    }
  }
  uint32_t key = (uint32_t)(local / 60);     // changes once per minute
  if (key == lastKey) return;
  lastKey = key;

  struct tm t;
  gmtime_r(&local, &t);                      // 'local' is already shifted by the timezone offset
  for (int i = 0; i < 3; i++) {
    Schedule &s = cfg.s[i];
    if (!s.en || s.dur == 0) continue;
    if (!runsOnDay(s, (int32_t)(local / 86400))) continue;
    if (s.h == t.tm_hour && s.m == t.tm_min) {
      if (firedKey[i] == key) { noteSkip("already_started"); break; }
      firedKey[i] = key;                     // a clock step backwards cannot start it twice
      if (!valveOn) { if (!openValve(s.dur, "schedule")) noteSkip("daily_limit"); }
      else { waitIdx = (int8_t)i; waited = s; waitSince = millis(); Serial.println("Schedule due while the valve is open: waiting up to 10 s"); }
      break;
    }
  }
}

// ------------------------------------------------------------
// Wi-Fi + setup portal
// ------------------------------------------------------------
// After an update or any soft restart the ESP8266's radio sometimes cannot join the saved Wi-Fi until the chip has had a
// real reset (seen on two controllers right after a network update; a power-cycle cured it). So after a soft restart
// the saved network gets a short first try WITHOUT the setup network; if that fails, the controller resets itself once
// and then tries the normal way (long wait, then the setup network). The marker lives in the last of the 64 RTC words
// that the daily budget stays within; it is read back before the reset, so a marker that cannot be stored means no reset
// (never a reset loop), and it is cleared as soon as it has been seen.
const uint32_t WIFI_RETRY_MARK = 0x57465231;          // "WFR1"
const uint32_t WIFI_RETRY_BLOCK = 127;
const uint16_t WIFI_FIRST_TRY_SEC = 30;

bool wifiRetryMarkSet() {
  uint32_t v = 0;
  return ESP.rtcUserMemoryRead(WIFI_RETRY_BLOCK, &v, sizeof(v)) && v == WIFI_RETRY_MARK;
}
void wifiRetryMark(uint32_t v) { ESP.rtcUserMemoryWrite(WIFI_RETRY_BLOCK, &v, sizeof(v)); }

void startWifi(bool forcePortal) {
  WiFi.mode(WIFI_STA);
  WiFiManager wm;
  WiFiManagerParameter pSrv("srv",  "Server LAN IP",             settings.server, 39);
  WiFiManagerParameter pId("id",    "System ID (from the app)",   settings.devId,  23);
  // The saved password is never put into the page: the field starts empty, and an empty entry keeps the saved one.
  WiFiManagerParameter pPw("pw",    "System password (from the app; leave empty to keep the saved one)", "", 39, "type='password'");
  wm.addParameter(&pSrv);
  wm.addParameter(&pId);
  wm.addParameter(&pPw);
  wm.setSaveConfigCallback([]() { shouldSaveSettings = true; });
  wm.setConfigPortalTimeout(180);
  wm.setConnectTimeout(WIFI_CONNECT_TIMEOUT_SEC);   // keep trying the saved Wi-Fi while a slow router starts
  // Only the pages that are needed. The menu only hides links, WiFiManager registers its firmware-upload,
  // erase, info and restart pages in any case. So we register these routes FIRST (the callback runs before
  // WiFiManager adds its own, and the first match wins) and answer 404. The upload needs an (empty) upload
  // handler too, otherwise WiFiManager's own upload handler would still receive the file.
  std::vector<const char*> menu = {"wifi", "param", "exit"};
  wm.setMenu(menu);
  wm.setWebServerCallback([&wm]() {
    static const char* const blocked[] = {"/update", "/u", "/erase", "/info", "/i", "/restart", "/r"};
    for (const char* uri : blocked)
      wm.server->on(uri, HTTP_ANY, [&wm]() { wm.server->send(404, "text/plain", "Not found"); }, []() {});
  });

  bool ok;
  if (forcePortal) {
    ok = wm.startConfigPortal("GardenValve-Setup", SETUP_AP_PASSWORD);
  } else {
    bool retried = wifiRetryMarkSet();
    if (retried) wifiRetryMark(0);                         // seen: the normal way from here on
    bool firstTry = !retried && ESP.getResetInfoPtr()->reason == REASON_SOFT_RESTART;
    if (firstTry) {
      wm.setEnableConfigPortal(false);                     // no setup network on this attempt
      wm.setConnectTimeout(WIFI_FIRST_TRY_SEC);
      Serial.println("Soft restart: short first try of the saved Wi-Fi");
    }
    ok = wm.autoConnect("GardenValve-Setup", SETUP_AP_PASSWORD);
    if (!ok && firstTry) {
      wifiRetryMark(WIFI_RETRY_MARK);
      if (wifiRetryMarkSet()) {
        Serial.println("Saved Wi-Fi did not connect after a soft restart: resetting once and trying again");
        delay(300);
        ESP.reset();
      }
      wm.setEnableConfigPortal(true);                      // could not store the marker: no reset, do it the normal way
      wm.setConnectTimeout(WIFI_CONNECT_TIMEOUT_SEC);
      ok = wm.autoConnect("GardenValve-Setup", SETUP_AP_PASSWORD);
    }
  }
  // Save whenever the entries differ from what was loaded. Relying on the Wi-Fi "saved" callback alone loses the
  // values when only the Setup page was submitted (they would work until the next restart, then be gone).
  bool changed = strcmp(settings.server, pSrv.getValue()) != 0 || strcmp(settings.devId, pId.getValue()) != 0 ||
                 pPw.getValue()[0] != '\0';
  strlcpy(settings.server, pSrv.getValue(),  sizeof(settings.server));
  strlcpy(settings.devId,  pId.getValue(),   sizeof(settings.devId));
  if (pPw.getValue()[0] != '\0') strlcpy(settings.pass, pPw.getValue(), sizeof(settings.pass));
  if (shouldSaveSettings || changed) saveSettings();
  // (1.0.56) Only now give up on a failed connection: values typed on the Setup page and submitted without a
  // working Wi-Fi (the portal then timed out or was left with Exit) are on flash before the restart.
  if (!ok) {
    Serial.println("Wi-Fi/portal failed, restarting");
    delay(500);
    ESP.restart();
  }
}

// ------------------------------------------------------------
// Network updates (OTA).
// Closed by default: the update service is not even running (no network port is open). The server opens a
// window by sending the "ota" command (encrypted MQTT) with a one-time password; only then is the service
// started, with that password. Every update must also carry a signature made with the private key that
// belongs to sign_key.h.
// The ESP8266 core keeps the FIRST password it is given: changing it while the service runs is silently
// ignored (found on core 3.1.2 with a stock-library control test). So there is one window per start: when
// it ends without an update, the controller restarts (as soon as the valve is closed), which closes the
// service. An update that succeeds restarts the controller by itself.
// ------------------------------------------------------------
bool     otaWindow    = false;
bool     otaKeyBroken = false;    // sign_key.h could not be read: refuse all network updates
uint32_t otaCloseAt   = 0;        // millis() when the window ends
bool     otaStarted   = false;    // the update service has been started since this start-up
bool     otaRestart   = false;    // restart as soon as the valve is closed
char     otaPw[41];

bool startOtaWindow(const char* password, uint32_t seconds) {
  if (otaKeyBroken || !password) return false;
  if (otaStarted) {               // the password cannot be changed any more: start over cleanly, ask again
    otaWindow  = false;
    otaRestart = true;
    Serial.println("A window was already used since this start-up: restarting, ask again in a minute");
    return false;
  }
  strlcpy(otaPw, password, sizeof(otaPw));
  ArduinoOTA.setPassword(otaPw);
  ArduinoOTA.begin(false);        // false = no mDNS; the server uses the IP this controller reports
  otaStarted = true;
  otaWindow  = true;
  otaCloseAt = millis() + seconds * 1000UL;
  Serial.printf("Network update window open for %u s\n", (unsigned)seconds);
  return true;
}

void closeOtaWindow() {
  otaWindow  = false;
  otaRestart = true;              // the only way to close the service and to forget the password
  Serial.println("Network update window closed: restarting once the valve is closed");
}

// Only firmware signed with our private key is accepted, whatever way it arrives (network update window
// or any other upload). This must run FIRST in setup(), before the setup portal can be opened.
void installSignatureCheck() {
  static BearSSL::PublicKey signPubKey(SIGN_PUBKEY);
  static BearSSL::HashSHA256 signHash;
  static BearSSL::SigningVerifier signVerifier(&signPubKey);
  if (!signPubKey.isRSA()) {
    otaKeyBroken = true;
    Serial.println("sign_key.h: the key could not be read; network updates are off");
    return;
  }
  Update.installSignature(&signHash, &signVerifier);
  Serial.println("Firmware updates must be signed");
}

void setupOta() {
  if (otaKeyBroken) return;
  ArduinoOTA.setHostname(settings.devId);
  ArduinoOTA.onStart([]() {
    // Only a firmware image may be sent this way. A filesystem upload would overwrite settings.json and
    // config.json before the signature (checked at the end) could refuse it. NOT yet compiled or tried on a
    // controller (1.0.54): see docs/08.
    if (ArduinoOTA.getCommand() != U_FLASH) {
      Serial.println("Network update refused: only firmware images are accepted");
      if (valveOn) closeValve("ota");      // recorded as what it really was, not charged at its planned length
      relayWrite(false);
      ESP.restart();
      return;
    }
    // An update blocks the main loop, so the valve must be shut before it begins.
    if (valveOn) closeValve("ota");
    relayWrite(false);
    Serial.println("Firmware update starting");
  });
  ArduinoOTA.onEnd([]() { Serial.println("Firmware update done, restarting"); });
  ArduinoOTA.onError([](ota_error_t e) {
    Serial.printf("Firmware update error %u\n", (unsigned)e);
  });
  Serial.println("Network updates: signed firmware only; the update service starts only when the server opens a window");
}

// ------------------------------------------------------------
void setup() {
  // Valve must be closed from the very first moment
  relayOff();

  Serial.begin(115200);
  budgetRestore();   // the daily water budget survives a crash or a reset (not a power cut)
  Serial.println();
  Serial.println("Garden valve controller " FW_VERSION);
  Serial.printf("Last restart: %s\n", resetReasonText());

  installSignatureCheck();      // before anything can accept an upload (including the setup portal)

  LittleFS.begin();
  loadSettings();
  loadConfig();

  pinMode(PORTAL_PIN, INPUT_PULLUP);
  bool forcePortal = (digitalRead(PORTAL_PIN) == LOW);
  if (settings.server[0] == '\0' || settings.devId[0] == '\0') forcePortal = true;

  startWifi(forcePortal);
  setupOta();

  // UTC; the timezone offset is applied in code. With USE_SERVER_NTP the home server (the same address the
  // controller already uses for MQTT) is asked first, so schedules still run after a power cut while the
  // internet is down, and nobody outside the house can shift the clock. The internet servers stay as a
  // fallback. The SNTP client keeps the pointer, so the name must live as long as the program: settings.server does.
#if USE_SERVER_NTP
  configTime(0, 0, settings.server, "pool.ntp.org", "time.google.com");
#else
  configTime(0, 0, "pool.ntp.org", "time.google.com");
#endif

  tCmd    = String("garden/") + settings.devId + "/cmd";
  tCfg    = String("garden/") + settings.devId + "/config";
  tState  = String("garden/") + settings.devId + "/state";
  tOnline = String("garden/") + settings.devId + "/online";
  tAck    = String("garden/") + settings.devId + "/ack";

  // TLS, pinned: only a broker that owns the key in server_key.h is accepted (no CA, no clock needed).
  serverKey = new BearSSL::PublicKey(SERVER_PUBKEY);
  // Repair for the ESP8266 core (seen with 3.1.2): it hands an EC key to the TLS code as a 64-byte point
  // WITHOUT its leading 0x04 marker. Such a point is invalid, so every handshake failed at once with
  // "TLS error 27, invalid signature" although the key itself was right. Put the marker back. (If a later
  // core returns a correct 65-byte point, nothing is changed.)
  if (serverKey->isEC()) {
    br_ec_public_key* ec = const_cast<br_ec_public_key*>(serverKey->getEC());
    if (ec->qlen == 64) {
      uint8_t* q = (uint8_t*)malloc(65);
      if (q) {
        q[0] = 0x04;
        memcpy(q + 1, ec->q, 64);
        ec->q = q;
        ec->qlen = 65;
      }
    }
    if (ec->curve != BR_EC_secp256r1)              // only a warning: this field was not verified on core 3.1.2
      Serial.printf("Warning: the broker key reports curve %d, not P-256 (%d)\n", (int)ec->curve, (int)BR_EC_secp256r1);
    if (ec->qlen != 65 || ec->q[0] != 0x04) {      // not a usable P-256 point: refuse to talk rather than fail oddly
      delete serverKey;
      serverKey = new BearSSL::PublicKey();         // an empty key: neither RSA nor EC
    }
  }
  if (serverKey->isRSA() || serverKey->isEC()) {
    secureClient.setKnownKey(serverKey, BR_KEYTYPE_SIGN);
    secureClient.setBufferSizes(1024, 512);   // small buffers: the ESP8266 has little RAM
    secureClient.setTimeout(3000);            // keep blocking connects short (valve timer runs in loop)
    mqtt.setClient(secureClient);
  } else {
    tlsBroken = true;
    Serial.println("server_key.h: the key could not be read.");
  }
  mqtt.setServer(settings.server, MQTT_PORT);
  mqtt.setSocketTimeout(3);
  mqtt.setBufferSize(1024);
  mqtt.setCallback(onMessage);
}

void loop() {
  uptimeSec();   // keeps the 49.7-day rollover counter current even while idle and offline
  // 1. Safety first: close the valve when its time is up (independent of network and clock)
  if (valveOn && budgetLeftSec() == 0) closeValve("daily_limit");
  else if (valveOn && remainingSec() == 0) closeValve("timeout");

  // 1a. With a driven output (RELAY_FLOAT_OFF 0) the "off" level is written again once a second while the valve is
  // closed, so an output disturbed by noise is corrected within a second. It is not counted in relayOps (it is not a
  // change). It cannot help against a floating input (RELAY_FLOAT_OFF 1) or a relay contact that is stuck.
#if !RELAY_FLOAT_OFF
  static uint32_t lastReassertMs = 0;
  if (!valveOn && millis() - lastReassertMs >= 1000) {
    lastReassertMs = millis();
    digitalWrite(RELAY_PIN, !RELAY_ON_LEVEL);
  }
#endif

  // 1b. Network updates: the window closes by itself (see the OTA section)
  if (!otaKeyBroken) {
    if (otaWindow) {
      ArduinoOTA.handle();
      if ((int32_t)(millis() - otaCloseAt) >= 0) closeOtaWindow();
    }
    if (otaRestart && !valveOn) {
      Serial.println("Restarting to close the update service");
      delay(200);
      ESP.restart();
    }
  }

  // 2. Network
  if (WiFi.status() == WL_CONNECTED) {
    if (!mqtt.connected()) {
      // A connection attempt blocks for several seconds when the broker is unreachable. Not while the valve is about
      // to close: it closes on time first (step 1 of the next pass), and the attempt follows afterwards.
      bool closingSoon = valveOn && (remainingSec() < 15 || budgetLeftSec() < 15);
      if (!closingSoon) mqttConnect();
    } else mqtt.loop();
  }

  // 3. Schedules (twice a second is plenty)
  static uint32_t lastChk = 0;
  if (millis() - lastChk >= 500) {
    lastChk = millis();
    checkSchedules();
  }

  // 3b. Keep the saved budget clock current (RTC memory: no flash wear). Without this a reset long after the
  // last run restarts the clock at that run's end, and the idle hours in between would not count.
  static uint32_t lastBudgetSave = 0;
  if (millis() - lastBudgetSave >= BUDGET_SAVE_MS) {
    lastBudgetSave = millis();
    budgetSave();
  }

  // 3c. A save that failed is tried again once a minute (and reported as applied once it works).
  static uint32_t lastSaveRetry = 0;
  if ((cfgSavePending || settingsSavePending) && millis() - lastSaveRetry >= 60000UL) {
    lastSaveRetry = millis();
    if (settingsSavePending) saveSettings();
    if (cfgSavePending && saveConfig()) publishState();
  }

  // 4. Heartbeat
  static uint32_t lastHb = 0;
  if (millis() - lastHb >= HEARTBEAT_MS) {
    lastHb = millis();
    publishState();
  }
}
