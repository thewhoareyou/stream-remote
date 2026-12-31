#!/bin/bash
# stream-remote macOS install — controller + agent only (no browser
# extension/native host: actuation is via `open`/`osascript`/devin CLI).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
AGENTS="$HOME/Library/LaunchAgents"

echo "== controller env =="
FRESH_ENV=0
if [ ! -f "$REPO/deploy/macos/controller.env" ]; then
    sed "s|__STREAM_REMOTE_ROOT__|$REPO|g" \
        "$REPO/deploy/macos/controller.env.example" \
        > "$REPO/deploy/macos/controller.env"
    chmod 600 "$REPO/deploy/macos/controller.env"
    FRESH_ENV=1
    echo "wrote $REPO/deploy/macos/controller.env"
else
    echo "controller.env already exists — leaving it"
fi

echo "== python venv deps =="
if [ ! -x "$REPO/.venv/bin/python" ]; then
    python3 -m venv "$REPO/.venv"
fi
"$REPO/.venv/bin/pip" install -q -r "$REPO/controller/requirements.txt"
echo "deps ok"

echo "== LaunchAgent =="
chmod +x "$REPO/deploy/macos/run-controller.sh"
mkdir -p "$AGENTS"
sed "s|__STREAM_REMOTE_ROOT__|$REPO|g" \
    "$REPO/deploy/macos/com.streamremote.controller.plist" \
    > "$AGENTS/com.streamremote.controller.plist"
launchctl bootstrap "gui/$(id -u)" \
    "$AGENTS/com.streamremote.controller.plist" 2>/dev/null \
    || launchctl kickstart -k "gui/$(id -u)/com.streamremote.controller"
echo "installed + started com.streamremote.controller"

echo "== actuation helper =="
"$REPO/deploy/macos/install-helper.sh"

echo "== pairing token =="
"$REPO/deploy/pairing.sh" --macos || true

echo "== LAN TLS (no-tailscale path) =="
if [ "$FRESH_ENV" = 1 ]; then
    "$REPO/deploy/tls.sh" --install-env "$REPO/deploy/macos/controller.env" || true
else
    "$REPO/deploy/tls.sh" --show || true
fi

cat <<'NEXT'

== remaining manual steps ==
1. Restart the controller so it picks up the token hash:
       launchctl kickstart -k gui/$(id -u)/com.streamremote.controller
2. Expose it to the phone (pick a free port):
       tailscale serve --bg --https=8999 http://127.0.0.1:8787
   or any HTTPS reverse proxy / reachable base URL.
3. Add the host in the app: label + https endpoint + the token above;
   the host picker selects which machine a command goes to.
4. VLM tier (screenshot -> local model -> synthesized events) runs
   through ONE binary: deploy/macos/bin/streamremote-helper. Grant it
   Screen Recording + Accessibility — the app's "Grant needed" button
   pops the native dialogs, or toggle it in Privacy & Security.
   The model is local: `ollama pull ahmadwaqar/holo-3.1:4b`
   (override via STREAM_REMOTE_OLLAMA / STREAM_REMOTE_MODEL).
NEXT
