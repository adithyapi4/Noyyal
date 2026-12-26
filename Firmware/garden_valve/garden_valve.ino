/*
  Garden valve controller - Wemos/LOLIN D1 mini (ESP8266)

  - MQTT to the home server over the LAN, always encrypted with TLS on port 8883. The controller only
    talks to a broker that owns the public key in server_key.h (the sketch will not compile without it).
  - Schedules are stored on the device and run locally (needs NTP time).
  - MAX WATER TIME: every valve opening (manual or scheduled) is capped at
    cfg.maxRunSec. It starts at DEFAULT_MAX_RUN_SEC and can be changed remotely
    with the config message (field "maxRunSec"). It is saved to flash.

  MQTT topics (<id> = device ID, which is also the MQTT username):
    garden/<id>/cmd     in   {"cmd":"on","duration":600,"id":"a1b2c3d4","exp":1790000000}
                             | {"cmd":"off","id":"..."} | {"cmd":"status"}
                             "on" needs "exp" (unix time): a command that arrives after it is refused.
                             (the sender must NEVER publish this retained)
    garden/<id>/ack     out  answer to every command that has an id:
                             {"id":"a1b2c3d4","cmd":"on","ok":true,"reason":"","valve":"on"}
                             reason when ok=false: expired | no_time | already_on | bad
    garden/<id>/config  in   retained:
                             {"ver":3,"maxRunSec":900,"tzMin":330,
                              "schedules":[{"en":true,"days":127,"h":6,"m":0,"dur":600}, ...up to 3]}
                             days = bitmask, bit0=Sunday ... bit6=Saturday (127 = every day)
                             ver must change whenever the config changes
    garden/<id>/state   out  retained JSON status
    garden/<id>/online  out  retained "online" / "offline" (last will)

  Network updates (OTA): set OTA_PASSWORD below. The first upload must be over USB; after
  that, new versions are pushed from the server with "manage.py flash".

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
#include "server_key.h"

// ======================= EDIT THESE =======================
#define FW_VERSION "1.0.1"

const uint8_t  RELAY_PIN           = D1;     // PLACEHOLDER: pin that drives the relay
const uint8_t  RELAY_ON_LEVEL      = HIGH;   // PLACEHOLDER: HIGH = active-high, LOW = active-low

const uint32_t DEFAULT_MAX_RUN_SEC = 900;    // MAX WATER TIME used until the server sends one (15 min)
const uint32_t MIN_MAX_RUN_SEC     = 10;     // config values below this are rejected
const uint32_t HARD_CEILING_SEC    = 4UL * 3600UL;  // config values above this are rejected (guards bad data)

const int      DEFAULT_TZ_MIN      = 330;    // India (UTC+5:30); also changeable via config "tzMin"
const uint8_t  PORTAL_PIN          = D5;     // hold to GND while powering on to force the setup portal
const uint32_t HEARTBEAT_MS        = 30000;

// Password for pushing new firmware over the LAN. Leave empty to turn network updates off.
// It must match GARDEN_OTA_PASSWORD on the server. Use a long random value.
const char OTA_PASSWORD[] = "";

// Password of the controller's own setup Wi-Fi ("GardenValve-Setup"). REQUIRED: 8 to 63 characters,
// the sketch will not compile while it is empty. You type it on your phone when you join the setup Wi-Fi.
// Anyone who joins that Wi-Fi can reconfigure the controller, so make it long and keep it private.
const char SETUP_AP_PASSWORD[] = "";
// ==========================================================

static_assert(sizeof(SETUP_AP_PASSWORD) >= 9 && sizeof(SETUP_AP_PASSWORD) <= 64,
              "Set SETUP_AP_PASSWORD (8 to 63 characters) in the EDIT THESE block");

struct Schedule {
  bool     en   = false;
  uint8_t  days = 0;
  uint8_t  h    = 0;
  uint8_t  m    = 0;
  uint16_t dur  = 0;   // seconds
};

struct Config {
  uint32_t ver       = 0;
  uint32_t maxRunSec = DEFAULT_MAX_RUN_SEC;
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

// MQTT is always TLS on this port. The broker has no unencrypted listener for controllers.
const uint16_t MQTT_PORT = 8883;
static_assert(sizeof(SERVER_PUBKEY) > 1,
              "server_key.h is empty. Run 'sudo garden-make-cert' on the server and save its output as server_key.h.");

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
void relayWrite(bool on) {
  digitalWrite(RELAY_PIN, on ? RELAY_ON_LEVEL : !RELAY_ON_LEVEL);
}

bool timeOk() { return time(nullptr) > 1700000000; }

uint32_t effDurSec() { return reqDurSec < cfg.maxRunSec ? reqDurSec : cfg.maxRunSec; }

uint32_t remainingSec() {
  if (!valveOn) return 0;
  uint32_t elapsed = (millis() - openedAt) / 1000;
  uint32_t d = effDurSec();
  return elapsed >= d ? 0 : d - elapsed;
}

void publishState() {
  if (!mqtt.connected()) return;
  JsonDocument d;
  d["valve"]        = valveOn ? "on" : "off";
  d["src"]          = valveOn ? valveSrc : "none";
  d["remainingSec"] = remainingSec();
  d["last"]         = lastReason;
  d["maxRunSec"]    = cfg.maxRunSec;
  d["cfgVer"]       = cfg.ver;
  d["timeOk"]       = timeOk();
  if (timeOk()) d["ts"] = (uint32_t)time(nullptr);
  d["rssi"]         = WiFi.RSSI();
  d["ip"]           = WiFi.localIP().toString();
  d["uptime"]       = millis() / 1000;
  d["fw"]           = FW_VERSION;
  char buf[512];
  size_t n = serializeJson(d, buf, sizeof(buf));
  mqtt.publish(tState.c_str(), (const uint8_t*)buf, n, true);
}

void openValve(uint32_t durSec, const char* source) {
  // 0 (missing) or anything above the max water time is capped to the max water time
  if (durSec == 0 || durSec > cfg.maxRunSec) durSec = cfg.maxRunSec;
  reqDurSec = durSec;
  openedAt  = millis();
  valveSrc  = source;
  valveOn   = true;
  relayWrite(true);
  Serial.printf("Valve ON for %u s (%s)\n", durSec, source);
  publishState();
}

void closeValve(const char* why) {
  relayWrite(false);
  valveOn    = false;
  lastReason = why;
  Serial.printf("Valve OFF (%s)\n", why);
  publishState();
}

// ------------------------------------------------------------
// Flash storage
// ------------------------------------------------------------
void loadSettings() {
  File f = LittleFS.open("/settings.json", "r");
  if (!f) return;
  JsonDocument d;
  if (!deserializeJson(d, f)) {
    strlcpy(settings.server, d["server"] | "",  sizeof(settings.server));
    strlcpy(settings.devId,  d["devId"]  | "",  sizeof(settings.devId));
    strlcpy(settings.pass,   d["pass"]   | "",  sizeof(settings.pass));
  }
  f.close();
}

void saveSettings() {
  JsonDocument d;
  d["server"] = settings.server;
  d["devId"]  = settings.devId;
  d["pass"]   = settings.pass;
  File f = LittleFS.open("/settings.json", "w");
  if (!f) return;
  serializeJson(d, f);
  f.close();
}

// Applies a config JSON onto cfg, field by field, rejecting out-of-range values.
void applyConfigJson(JsonVariantConst d) {
  cfg.ver = d["ver"] | cfg.ver;

  uint32_t mr = d["maxRunSec"] | cfg.maxRunSec;
  if (mr >= MIN_MAX_RUN_SEC && mr <= HARD_CEILING_SEC) cfg.maxRunSec = mr;
  else Serial.println("maxRunSec out of range, ignored");

  int tz = d["tzMin"] | cfg.tzMin;
  if (tz >= -720 && tz <= 840) cfg.tzMin = tz;

  if (!d["catchUp"].isNull()) cfg.catchUp = d["catchUp"] | false;

  JsonArrayConst arr = d["schedules"];
  if (!arr.isNull()) {
    for (int i = 0; i < 3; i++) cfg.s[i] = Schedule();
    int i = 0;
    for (JsonObjectConst o : arr) {
      if (i >= 3) break;
      Schedule &s = cfg.s[i++];
      int days = o["days"] | 0;
      int h    = o["h"]    | 0;
      int m    = o["m"]    | 0;
      int dur  = o["dur"]  | 0;
      s.en   = o["en"] | false;
      s.days = (uint8_t)(days & 0x7F);
      s.h    = (uint8_t)constrain(h, 0, 23);
      s.m    = (uint8_t)constrain(m, 0, 59);
      s.dur  = (uint16_t)constrain(dur, 0, (int)HARD_CEILING_SEC);
    }
  }
}

void saveConfig() {
  JsonDocument d;
  d["ver"]       = cfg.ver;
  d["maxRunSec"] = cfg.maxRunSec;
  d["tzMin"]     = cfg.tzMin;
  d["catchUp"]   = cfg.catchUp;
  JsonArray a = d["schedules"].to<JsonArray>();
  for (int i = 0; i < 3; i++) {
    JsonObject o = a.add<JsonObject>();
    o["en"]   = cfg.s[i].en;
    o["days"] = cfg.s[i].days;
    o["h"]    = cfg.s[i].h;
    o["m"]    = cfg.s[i].m;
    o["dur"]  = cfg.s[i].dur;
  }
  File f = LittleFS.open("/config.json", "w");
  if (!f) return;
  serializeJson(d, f);
  f.close();
}

void loadConfig() {
  File f = LittleFS.open("/config.json", "r");
  if (!f) return;
  JsonDocument d;
  if (!deserializeJson(d, f)) applyConfigJson(d);
  f.close();
}

// ------------------------------------------------------------
// MQTT
// ------------------------------------------------------------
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

void handleCmd(JsonDocument &d) {
  const char* c  = d["cmd"] | "";
  const char* id = d["id"]  | "";
  if (strlen(id) > 16) id = "";                       // ignore absurd ids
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
    openValve(dur, "manual");
    publishAck(id, c, true, "");
  } else if (!strcmp(c, "off")) {
    bool was = valveOn;
    if (valveOn) closeValve("manual_off");
    else publishState();
    publishAck(id, c, true, was ? "" : "already_off");
  } else if (!strcmp(c, "status")) {
    publishState();
  }
}

void handleConfig(JsonDocument &d) {
  uint32_t ver = d["ver"] | 0u;
  if (ver != 0 && ver == cfg.ver) return;   // already applied
  applyConfigJson(d);
  saveConfig();
  Serial.printf("Config v%u applied (maxRunSec=%u)\n", cfg.ver, cfg.maxRunSec);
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

  // username = device ID, so the broker ACL (garden/%u/#) confines this device to its own topics
  bool ok = mqtt.connect(settings.devId, settings.devId, settings.pass,
                         tOnline.c_str(), 0, true, "offline");
  if (ok) {
    Serial.println("MQTT connected (TLS)");
    mqtt.publish(tOnline.c_str(), "online", true);
    mqtt.subscribe(tCmd.c_str());
    mqtt.subscribe(tCfg.c_str());
    publishState();
  } else {
    Serial.printf("MQTT connect failed, rc=%d\n", mqtt.state());
  }
}

// ------------------------------------------------------------
// Schedules
// ------------------------------------------------------------
// Once per boot, as soon as the clock is valid: if a schedule's window (start .. start+duration)
// is open right now, water for the time that is left. Looks back one day so windows that
// cross midnight work. Never longer than the maximum water time (openValve caps it).
void catchUpOnce(time_t local) {
  struct tm t;
  gmtime_r(&local, &t);
  int32_t nowSec = t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec;
  int32_t best = 0;
  for (int i = 0; i < 3; i++) {
    Schedule &s = cfg.s[i];
    if (!s.en || s.dur == 0) continue;
    for (int back = 0; back <= 1; back++) {
      int wday = (t.tm_wday - back + 7) % 7;
      if (!(s.days & (1 << wday))) continue;
      int32_t elapsed = back * 86400 + nowSec - (s.h * 3600 + s.m * 60);
      if (elapsed < 0 || elapsed >= (int32_t)s.dur) continue;
      int32_t left = (int32_t)s.dur - elapsed;
      if (left > best) best = left;
    }
  }
  if (best >= 10 && !valveOn) {
    Serial.printf("Catch-up: missed schedule still open, watering %d s\n", (int)best);
    openValve((uint32_t)best, "catchup");
  }
}

void checkSchedules() {
  static uint32_t lastKey = 0;
  static bool catchUpDone = false;
  if (!timeOk()) return;
  time_t local = time(nullptr) + (time_t)cfg.tzMin * 60;
  if (!catchUpDone) {
    catchUpDone = true;                      // only the first time the clock is valid after boot
    if (cfg.catchUp) catchUpOnce(local);
  }
  uint32_t key = (uint32_t)(local / 60);     // changes once per minute
  if (key == lastKey) return;
  lastKey = key;

  struct tm t;
  gmtime_r(&local, &t);                      // 'local' is already shifted by the timezone offset
  for (int i = 0; i < 3; i++) {
    Schedule &s = cfg.s[i];
    if (!s.en || s.dur == 0) continue;
    if (!(s.days & (1 << t.tm_wday))) continue;
    if (s.h == t.tm_hour && s.m == t.tm_min) {
      if (!valveOn) openValve(s.dur, "schedule");
      else Serial.println("Schedule skipped: valve already open");
      break;
    }
  }
}

// ------------------------------------------------------------
// Wi-Fi + setup portal
// ------------------------------------------------------------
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
  wm.setConnectTimeout(30);

  bool ok = forcePortal ? wm.startConfigPortal("GardenValve-Setup", SETUP_AP_PASSWORD)
                        : wm.autoConnect("GardenValve-Setup", SETUP_AP_PASSWORD);
  if (!ok) {
    Serial.println("Wi-Fi/portal failed, restarting");
    delay(500);
    ESP.restart();
  }
  strlcpy(settings.server, pSrv.getValue(),  sizeof(settings.server));
  strlcpy(settings.devId,  pId.getValue(),   sizeof(settings.devId));
  if (pPw.getValue()[0] != '\0') strlcpy(settings.pass, pPw.getValue(), sizeof(settings.pass));
  if (shouldSaveSettings) saveSettings();
}

// ------------------------------------------------------------
// Network updates (OTA). Off unless OTA_PASSWORD is set above.
// ------------------------------------------------------------
bool otaOn = false;

void setupOta() {
  if (OTA_PASSWORD[0] == '\0') {
    Serial.println("Network updates are off (OTA_PASSWORD is empty)");
    return;
  }
  ArduinoOTA.setHostname(settings.devId);
  ArduinoOTA.setPassword(OTA_PASSWORD);
  ArduinoOTA.onStart([]() {
    // An update blocks the main loop, so the valve must be shut before it begins.
    if (valveOn) closeValve("ota");
    relayWrite(false);
    Serial.println("Firmware update starting");
  });
  ArduinoOTA.onEnd([]() { Serial.println("Firmware update done, restarting"); });
  ArduinoOTA.onError([](ota_error_t e) {
    Serial.printf("Firmware update error %u\n", (unsigned)e);
  });
  ArduinoOTA.begin(false);   // false = no mDNS; the server uses the IP this controller reports
  otaOn = true;
  Serial.println("Network updates are on");
}

// ------------------------------------------------------------
void setup() {
  // Valve must be closed from the very first moment
  digitalWrite(RELAY_PIN, !RELAY_ON_LEVEL);
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, !RELAY_ON_LEVEL);

  Serial.begin(115200);
  Serial.println();
  Serial.println("Garden valve controller " FW_VERSION);

  LittleFS.begin();
  loadSettings();
  loadConfig();

  pinMode(PORTAL_PIN, INPUT_PULLUP);
  bool forcePortal = (digitalRead(PORTAL_PIN) == LOW);
  if (settings.server[0] == '\0' || settings.devId[0] == '\0') forcePortal = true;

  startWifi(forcePortal);
  setupOta();

  configTime(0, 0, "pool.ntp.org", "time.google.com");   // UTC; timezone offset applied in code

  tCmd    = String("garden/") + settings.devId + "/cmd";
  tCfg    = String("garden/") + settings.devId + "/config";
  tState  = String("garden/") + settings.devId + "/state";
  tOnline = String("garden/") + settings.devId + "/online";
  tAck    = String("garden/") + settings.devId + "/ack";

  // TLS, pinned: only a broker that owns the key in server_key.h is accepted (no CA, no clock needed).
  serverKey = new BearSSL::PublicKey(SERVER_PUBKEY);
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
  // 1. Safety first: close the valve when its time is up (independent of network and clock)
  if (valveOn && remainingSec() == 0) closeValve("timeout");

  // 1b. Lets the server push a new firmware (see setupOta)
  if (otaOn) ArduinoOTA.handle();

  // 2. Network
  if (WiFi.status() == WL_CONNECTED) {
    if (!mqtt.connected()) mqttConnect();
    else mqtt.loop();
  }

  // 3. Schedules (twice a second is plenty)
  static uint32_t lastChk = 0;
  if (millis() - lastChk >= 500) {
    lastChk = millis();
    checkSchedules();
  }

  // 4. Heartbeat
  static uint32_t lastHb = 0;
  if (millis() - lastHb >= HEARTBEAT_MS) {
    lastHb = millis();
    publishState();
  }
}
