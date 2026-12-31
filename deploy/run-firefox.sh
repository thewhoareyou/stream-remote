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
export XAUTHORITY="${XAUTHORITY:-/etc/moonlight-headless/Xauthority}"

# Repack the unsigned XPI from live firefox/ sources on every launch,
# so install-addon.py always temp-loads the current extension.
mkdir -p "$HOME/stream-remote/dist"
python3 - "$SCRIPT_DIR/../firefox" <<'PY'
import os, sys, zipfile
src, out = sys.argv[1], os.path.expanduser(
    "~/stream-remote/dist/stream-remote-unsigned.xpi")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for root, _, files in os.walk(src):
        for f in sorted(files):
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, src))
PY

/usr/bin/firefox -no-remote -marionette -profile "$PROFILE_DIR" "$@" &
ff_pid=$!
"$SCRIPT_DIR/install-addon.py" &
wait "$ff_pid"
