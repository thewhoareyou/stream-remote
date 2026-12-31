#!/bin/bash
# stream-remote managed Firefox launch — the ONE launch owner.
# Inherits the live session marker from the runtime dir so the extension's
# native helper can prove it's in this :99 session.
# --marionette opens the local automation socket so install-addon.py can
# temp-load the unsigned extension on every start (survives no restarts
# otherwise; unsigned sideloads are blocked on stable Firefox).
set -eu
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/stream-remote"
PROFILE_DIR="$HOME/.mozilla/stream-remote-profile"

export STREAM_REMOTE_SESSION
if [ -f "$RUNTIME_DIR/session" ]; then
    STREAM_REMOTE_SESSION="$(cat "$RUNTIME_DIR/session")"
else
    echo "warn: no session marker — controller may not be running" >&2
    STREAM_REMOTE_SESSION=""
fi
export STREAM_REMOTE_SOCK="$RUNTIME_DIR/bridge.sock"
export DISPLAY="${DISPLAY:-:99}"
if [ -z "${XAUTHORITY:-}" ]; then
    if [ -f /etc/moonlight-headless/Xauthority ]; then
        XAUTHORITY=/etc/moonlight-headless/Xauthority
    else
        XAUTHORITY="$HOME/.Xauthority"
    fi
fi
export XAUTHORITY
SR_DIR="${STREAM_REMOTE_DIR:-$HOME/stream-remote}"
# Firefox binary: overridable, else probe the common install locations
# (distro package, ESR, snap) instead of assuming /usr/bin/firefox.
FIREFOX_BIN="${FIREFOX_BIN:-}"
if [ -z "$FIREFOX_BIN" ]; then
    for c in /usr/bin/firefox /usr/bin/firefox-esr \
             /snap/bin/firefox /usr/lib/firefox/firefox; do
        [ -x "$c" ] && FIREFOX_BIN="$c" && break
    done
fi
FIREFOX_BIN="${FIREFOX_BIN:-firefox}"

# Repack the unsigned XPI from live firefox/ sources on every launch,
# so install-addon.py always temp-loads the current extension.
mkdir -p "$SR_DIR/dist"
python3 - "$SCRIPT_DIR/../firefox" "$SR_DIR/dist" <<'PY'
import os, sys, zipfile
src, outdir = sys.argv[1], sys.argv[2]
out = os.path.join(outdir, "stream-remote-unsigned.xpi")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for root, _, files in os.walk(src):
        for f in sorted(files):
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, src))
PY

"$FIREFOX_BIN" -no-remote -marionette -profile "$PROFILE_DIR" "$@" &
ff_pid=$!
"$SCRIPT_DIR/install-addon.py" &
wait "$ff_pid"
