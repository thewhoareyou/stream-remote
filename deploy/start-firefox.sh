#!/bin/bash
# Launch the managed Firefox on :99, fully detached from the caller's session.
# Safe to call over ssh: exports the session env itself, double-forks via
# setsid, logs to /tmp/sr-firefox.log.
set -u
export DISPLAY=:99
export XAUTHORITY=/etc/moonlight-headless/Xauthority
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1

if pgrep -f "firefox.*stream-remote-profile" >/dev/null; then
    echo "already running"
    exit 0
fi
setsid ~/stream-remote/deploy/run-firefox.sh \
    > /tmp/sr-firefox.log 2>&1 < /dev/null &
echo "launched pid=$!"
