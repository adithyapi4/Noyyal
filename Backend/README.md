# Backend (Noyyal 1.0.57)

* `app.py`: the API and the MQTT bridge (run by uvicorn, one worker)
* `manage.py`: admin command line (users, flash, audit, blocked addresses)
* `db.py`, `logic.py`, `push.py`, `flash.py`: storage, rules, notifications, signed-update checks and the one-time update window
* `test_*.py`: unit tests, run with `python3 -m unittest` inside the venv (`test_api.py` also needs `pip install httpx`)
* `deploy/`: `garden-backend.service` (systemd), `garden-broker-user` (root helper), `garden-make-cert` (broker key), `mosquitto-garden.conf`, `mosquitto-acl`
* `tools/`: put `espota.py` here for OTA flashing

Install: docs/01-Initial-Deployment.md. Day-to-day: docs/03-Maintenance.md.
