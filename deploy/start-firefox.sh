#!/bin/bash
# Launch the managed Firefox, fully detached from the caller's session.
# Safe to call over ssh: exports the session env itself, double-forks via
# setsid, logs to /tmp/sr-firefox.log.
#
# All host-specific values are overridable:
#   DISPLAY            X display (default :99, the headless session)
#   XAUTHORITY         X auth file (default: moonlight-headless path if
#                      it exists, else ~/.Xauthority)
#   STREAM_REMOTE_DIR  repo root (default: ~/stream-remote)
#   SR_FIREFOX_LOG     launch log (default: /tmp/sr-firefox.log)
set -u
export DISPLAY="${DISPLAY:-:99}"
if [ -z "${XAUTHORITY:-}" ]; then
    if [ -f /etc/moonlight-headless/Xauthority ]; then
        XAUTHORITY=/etc/moonlight-headless/Xauthority
    else
        XAUTHORITY="$HOME/.Xauthority"
    fi
fi
export XAUTHORITY
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1
SR_DIR="${STREAM_REMOTE_DIR:-$HOME/stream-remote}"
SR_LOG="${SR_FIREFOX_LOG:-/tmp/sr-firefox.log}"

if pgrep -f "firefox.*stream-remote-profile" >/dev/null; then
    echo "already running"
    exit 0
fi
setsid "$SR_DIR/deploy/run-firefox.sh" \
    > "$SR_LOG" 2>&1 < /dev/null &
echo "launched pid=$!"
