# Changelog

## 1.0.1
Security fixes from an independent review. Upgrading from 1.0.0 needs a new service file and the new backend (docs/03, "Updating the backend"); controllers keep working with 1.0.0 firmware, but update them to get the setup-network fix. **The firmware now needs `SETUP_AP_PASSWORD` set before it compiles.**
* Firmware: the setup Wi-Fi `GardenValve-Setup` is protected by a password you choose (`SETUP_AP_PASSWORD`, required); the saved controller password is no longer put in the setup page (an empty field keeps it); a Start command without a duration is refused (`bad`) instead of running for the full maximum.
* Backend: wrong "current password" in Change password is throttled, counted as a failed sign-in (address block) and written to the activity log; locked-account answers no longer reveal whether a user name exists (and take the same time); failures are tracked per /64 for IPv6; the default address block is now 24 hours (was permanent); request bodies over 32 KB get 413; a refresh token can no longer be used twice by simultaneous requests; `noyyal-admin flash` reads the controller status through the MQTT library instead of passing the broker password to `mosquitto_sub`.
* Service: private database folder (`/var/lib/garden` mode 700, `UMask=0077`) and more systemd restrictions.
* Docs: new "Server hardening" section (private folder, hiding other users' processes, pinning library versions), documented trade-offs (account lockout, unsigned OTA, unauthenticated time), updated setup, test checklist and API reference.
* Not changed: signed or per-controller OTA, refresh-token reuse detection, an independent hardware cutoff.

## 1.0.0
First complete release.
* Controllers: Start/Stop, up to three schedules, maximum water time, catch-up after restart, TLS-only MQTT (port 8883, pinned broker key), command acknowledgement, "already watering" protection, network (OTA) updates.
* Backend: users and admin role, per-user system access, IP blocklist (5 failures), watering notifications (FCM, per-user per-system switch), activity log, server-side firmware flashing, clean deletion of systems and users.
* App: Material 3 light/dark blue theme, systems list and detail, schedules, notifications switch, admin (systems, users, activity), launcher and notification icons.
