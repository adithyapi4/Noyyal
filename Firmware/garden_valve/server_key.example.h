// server_key.example.h  -  keep this file in the same folder as garden_valve.ino
//
// The broker's PUBLIC key. The controller only talks to a broker that proves it owns the matching
// private key, so nobody on the Wi-Fi can pretend to be your server or read the password.
//
// The sketch will NOT compile while SERVER_PUBKEY is empty. Generate the real file on the server:
//     sudo garden-make-cert
// It prints a complete server_key.h; copy this file to server_key.h and put the key in it, then flash the controller.
#pragma once

static const char SERVER_PUBKEY[] PROGMEM = R"KEY()KEY";
