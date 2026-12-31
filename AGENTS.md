# Working on stream-remote

## Hosts

- Mac (this machine): repo `~/Code/stream-remote`, LaunchAgent
  `com.streamremote.controller`, listening on 127.0.0.1:8787.
- XPS (Linux): `ssh 100.74.177.97`, repo `~/stream-remote`, service
  `stream-remote-controller.service` (systemd user), real working dir is
  `controller/` — the ledger DB lives at `controller/requests.db`.
- Git remote is the XPS; branch is `master` (not `main`).
  `deploy/publish.sh` produces the public snapshot with a different hash.

## Tests and verification

- Python suite: `python3 -m unittest discover -s tests` — 59 tests on the
  Mac; fastapi-dependent tests skip locally. On the XPS run inside the
  service venv: `~/stream-remote/.venv/bin/python3 -m unittest discover
  -s tests` — 75 tests, no skips.
- Extension harness: `node tests/skip-ad-repro.cjs` (no browser needed).
- Android unit tests DO run on this Mac — the toolchain is Homebrew:
  `cd android && JAVA_HOME=/opt/homebrew/opt/openjdk@21 ./gradlew
  :app:testDebugUnitTest`. SDK comes from
  `/opt/homebrew/share/android-commandlinetools` (see
  `android/local.properties`); `openjdk@21` is keg-only, so `JAVA_HOME`
  must be set explicitly — `java` is not on PATH.

## Restart after pulling

- Mac: `launchctl kickstart -k gui/501/com.streamremote.controller`
- XPS: `ssh 100.74.177.97 systemctl --user restart stream-remote-controller.service`
