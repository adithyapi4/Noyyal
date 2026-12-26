// sign_key.example.h  -  keep this file in the same folder as garden_valve.ino
//
// The PUBLIC half of your firmware signing key. A controller only installs a network update that was
// signed with the matching PRIVATE key (which stays on your PC, never on the server).
// The sketch will NOT compile while SIGN_PUBKEY is empty. Create the key pair once (docs/05):
//     openssl genrsa -out private.key 2048
//     openssl rsa -in private.key -outform PEM -pubout -out public.key
// then paste the whole content of public.key (including the BEGIN/END lines) between the markers below.
#pragma once

static const char SIGN_PUBKEY[] PROGMEM = R"KEY()KEY";
