// device_config.example.h
//
// YOUR wiring, passwords and site settings. Copy this file to device_config.h (same folder as garden_valve.ino) and edit
// the copy. device_config.h is never part of an update, so a new version of the sketch cannot put placeholder
// values back. Keep a copy of it with your keys (docs/07). Do not commit it (the .gitignore in the project lists it).
#pragma once

// Set this to 1 once you have gone through everything below. The sketch will not compile until you do: a wrong pin
// or relay level can leave the valve open.
#define CONFIG_CHECKED 0

// ---- the relay ------------------------------------------------------------------------------------------
const uint8_t  RELAY_PIN      = D1;      // PLACEHOLDER: the pin that drives your relay (D5 in the original build)
const uint8_t  RELAY_ON_LEVEL = HIGH;    // PLACEHOLDER: HIGH = active-high module, LOW = active-low module
// 1 = for an ACTIVE-LOW module that will not switch fully off from 3.3 V (green LED stays lit or dim, relay stays in):
//     "off" leaves the pin floating, so the module's own pull-up holds the relay off. Use with RELAY_ON_LEVEL = LOW.
//     CAUTION: a floating input is not defined by the controller. If the module has no pull-up of its own, or noise
//     reaches the wire, the relay can chatter or stay in. docs/06 explains how to test it and what to do instead.
// 0 = normal push-pull drive (the default).
#define RELAY_FLOAT_OFF 0

// ---- the setup button ----------------------------------------------------------------------------------
const uint8_t  PORTAL_PIN = D6;          // hold to GND while powering on to force the setup network. NOT the relay pin.

// ---- time and Wi-Fi ------------------------------------------------------------------------------------
// 1 = ask the home server for the time first (it must run an NTP service: docs/03, "Clock without internet").
// 0 = internet NTP only (the default, works without any setup on the server).
#define USE_SERVER_NTP 0

// How long to keep trying the saved home Wi-Fi at power-on before showing the setup network.
// Set it longer than your router needs to start.
const uint16_t WIFI_CONNECT_TIMEOUT_SEC = 240;

// Password of the controller's own setup Wi-Fi ("GardenValve-Setup"). REQUIRED: 8 to 63 characters. You type it
// on your phone when you join the setup Wi-Fi. Anyone who joins that Wi-Fi can reconfigure the controller,
// so make it long and keep it private.
const char SETUP_AP_PASSWORD[] = "";
