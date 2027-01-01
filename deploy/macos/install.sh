#!/bin/bash
# stream-remote macOS install — controller + agent only (no browser
# extension/native host: actuation is via `open`/`osascript`/devin CLI).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
AGENTS="$HOME/Library/LaunchAgents"

command -v python3 >/dev/null || {
    echo "missing python3 — install Xcode CLT: xcode-select --install" >&2
    exit 1; }
command -v openssl >/dev/null || {
    echo "missing openssl (macOS ships it; an old LibreSSL may need" >&2
    echo "  'brew install openssl' on PATH)" >&2
    exit 1; }
command -v swiftc >/dev/null || {
    echo "missing swiftc — the VLM helper can't build without Xcode CLT:" >&2
    echo "    xcode-select --install" >&2
    exit 1; }

. "$REPO/deploy/env-paths.sh"
ENV_FILE="$(sr_env_file "$REPO")"
DATA_DIR="$(sr_data_dir)"

echo "== controller env =="
FRESH_ENV=0
if [ ! -f "$ENV_FILE" ]; then
    mkdir -p "$(dirname "$ENV_FILE")" "$DATA_DIR"
    sed -e "s|__STREAM_REMOTE_ROOT__|$REPO|g" \
        -e "s|__DATA_DIR__|$DATA_DIR|g" \
        "$REPO/deploy/macos/controller.env.example" \
        > "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    FRESH_ENV=1
    echo "wrote $ENV_FILE"
else
    echo "controller.env already exists — leaving it ($ENV_FILE)"
fi

echo "== python venv deps =="
if [ ! -x "$REPO/.venv/bin/python" ]; then
    python3 -m venv "$REPO/.venv" || {
        echo "venv creation failed — python3 must support -m venv" >&2
        exit 1; }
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
"$REPO/deploy/pairing.sh" || true

echo "== LAN TLS (no-tailscale path) =="
if [ "$FRESH_ENV" = 1 ]; then
    "$REPO/deploy/tls.sh" --install-env "$ENV_FILE"
else
    "$REPO/deploy/tls.sh" --show || true
fi

TLS_ON=0
grep -q '^STREAM_REMOTE_TLS_CERT=.\+' "$ENV_FILE" \
    2>/dev/null && TLS_ON=1

cat <<NEXT

== remaining manual steps ==
1. Restart the controller so it picks up the token hash:
       launchctl kickstart -k gui/\$(id -u)/com.streamremote.controller
2. Expose it to the phone:
NEXT
if [ "$TLS_ON" = 1 ]; then
    cat <<'NEXT'
   - LAN (no tailscale): https://<this Mac's LAN IP>:8787 — the app
     shows the cert fingerprint at pairing; verify with
       deploy/tls.sh --show
   - Via tailscale instead: tailscale serve --bg --https=<PORT> \
       https+insecure://127.0.0.1:8787
NEXT
else
    cat <<'NEXT'
   - Via tailscale (pick a free port):
       tailscale serve --bg --https=8999 http://127.0.0.1:8787
   - Direct LAN HTTPS instead: deploy/tls.sh --install-env \
       <controller.env path shown above>, then restart the controller
NEXT
fi
cat <<'NEXT'
   or any HTTPS reverse proxy / reachable base URL.
3. Add the host in the app: label + https endpoint + the token above;
   the host picker selects which machine a command goes to.
4. VLM tier (screenshot -> local model -> synthesized events) runs
   through ONE binary: deploy/macos/bin/streamremote-helper. Grant it
   Screen Recording + Accessibility — the app's "Grant needed" button
   pops the native dialogs, or toggle it in Privacy & Security.
   The model is local: `ollama pull ahmadwaqar/holo-3.1:4b`
   (override via STREAM_REMOTE_OLLAMA / STREAM_REMOTE_MODEL).
   The off-hours reviewer also embeds phrases for episode clustering:
   `ollama pull nomic-embed-text` (STREAM_REMOTE_EMBED_MODEL).
NEXT
