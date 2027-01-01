#!/bin/bash
# stream-remote macOS install — controller + pairing window.
# Order matters: ALL configuration (env, token hash, TLS) lands BEFORE
# the LaunchAgent starts the controller — no manual restart afterwards.
# Actuation is via `open`/`osascript`; desktop capture/clicks are an
# explicit extra (deploy/macos/install-helper.sh).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
AGENTS="$HOME/Library/LaunchAgents"
# /Applications when writable (admin users, the common case — shows up
# in Launchpad); per-user fallback keeps non-admin installs working.
if [ -w /Applications ]; then
    APP_DST="/Applications/Stream Remote.app"
else
    APP_DST="$HOME/Applications/Stream Remote.app"
fi

echo "== preflight =="
command -v python3 >/dev/null || {
    echo "missing python3 — install Xcode CLT: xcode-select --install" >&2
    exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || {
    echo "python3 is too old — the controller needs 3.10+" >&2
    exit 1; }
python3 -c 'import venv' 2>/dev/null || {
    echo "python3 -m venv unavailable — install a full Python toolchain" >&2
    exit 1; }
command -v openssl >/dev/null || {
    echo "missing openssl (macOS ships it; an old LibreSSL may need" >&2
    echo "  'brew install openssl' on PATH)" >&2
    exit 1; }
command -v swiftc >/dev/null || {
    echo "missing swiftc — the pairing window can't build without" >&2
    echo "    Xcode Command Line Tools: xcode-select --install" >&2
    exit 1; }
echo "python3 $(python3 --version | awk '{print $2}') · openssl" \
    "$(openssl version | awk '{print $2}') · swiftc ok"

. "$REPO/deploy/env-paths.sh"

# An extracted archive is transient — relocate the runtime to the
# persistent per-user dir BEFORE anything references the source path
# (the LaunchAgent, app links and venv must outlive the download).
RUNTIME="$(sr_runtime_dir "$REPO")"
if [ "$RUNTIME" != "$REPO" ]; then
    echo "== runtime =="
    mkdir -p "$RUNTIME"
    for d in controller agent deploy; do
        if command -v rsync >/dev/null; then
            rsync -a --delete "$REPO/$d/" "$RUNTIME/$d/"
        else
            rm -rf "$RUNTIME/$d" && cp -R "$REPO/$d" "$RUNTIME/$d"
        fi
    done
    # contracts/ holds user edits (catalog) — never overwrite it
    [ -f "$RUNTIME/contracts/catalog.json" ] || \
        cp -R "$REPO/contracts" "$RUNTIME/"
    cp "$REPO/README.md" "$REPO/LICENSE" "$RUNTIME/" 2>/dev/null || true
    echo "runtime installed -> $RUNTIME (source folder can be removed)"
    REPO="$RUNTIME"
fi

ENV_FILE="$(sr_env_file "$REPO")"
DATA_DIR="$(sr_data_dir)"
PORT=""
[ -f "$ENV_FILE" ] && \
    PORT="$(sed -n 's/^STREAM_REMOTE_PORT=//p' "$ENV_FILE")"
PORT="${PORT:-8787}"
CTRL="http://127.0.0.1:$PORT"

# An occupied port we don't own must not be taken over or masked.
probe() { curl -sf -m 3 "$CTRL/v1/state" 2>/dev/null; }
if OUT="$(curl -s -m 3 -o /dev/null -w '%{http_code}' \
        "$CTRL/v1/state" 2>/dev/null)" && [ "$OUT" != "000" ]; then
    if probe | grep -q '"status"'; then
        echo "controller already answering on :$PORT — will keep it"
    else
        echo "port $PORT answers but is NOT this controller — check" >&2
        echo "    what owns it before continuing" >&2
        exit 1
    fi
fi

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
if ! "$REPO/.venv/bin/python" -c 'pass' 2>/dev/null; then
    # missing OR stale (e.g. a venv copied from another machine keeps
    # absolute shebangs and fails the exec — always rebuild)
    rm -rf "$REPO/.venv"
    python3 -m venv "$REPO/.venv" || {
        echo "venv creation failed — python3 must support -m venv" >&2
        exit 1; }
fi
"$REPO/.venv/bin/pip" install -q -r "$REPO/controller/requirements.txt"
echo "deps ok"

# Everything the controller reads at boot is finalized BEFORE it starts:
echo "== pairing token =="
"$REPO/deploy/pairing.sh" || true

echo "== LAN TLS (no-tailscale path) =="
if [ "$FRESH_ENV" = 1 ]; then
    "$REPO/deploy/tls.sh" --install-env "$ENV_FILE"
else
    "$REPO/deploy/tls.sh" --show || true
fi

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

# Bounded readiness check — the agent's own env file may flip the
# controller to HTTPS+pin, in which case trust that cert explicitly.
CERT="$(sed -n 's/^STREAM_REMOTE_TLS_CERT=//p' "$ENV_FILE" || true)"
BASE="$CTRL"; CA=()
if [ -n "$CERT" ]; then
    BASE="https://127.0.0.1:$PORT"; CA=(--cacert "$CERT")
fi
READY=0
for _ in $(seq 1 15); do
    curl -sf -m 3 "${CA[@]:+${CA[@]}}" "$BASE/v1/state" 2>/dev/null \
        | grep -q '"status"' && { READY=1; break; }
    sleep 1
done
[ "$READY" = 1 ] || {
    echo "controller did not answer $BASE/v1/state in time —" >&2
    echo "    check /tmp/stream-remote-controller.log" >&2
    exit 1; }
echo "controller healthy on :$PORT"

echo "== Tailscale (optional: use the remote away from home) =="
STREAM_REMOTE_ENV="$ENV_FILE" /usr/bin/python3 \
    "$REPO/deploy/tailscale_serve.py" --offer || true

echo "== pairing window =="
"$REPO/deploy/macos/menubar/build-menubar.sh"
mkdir -p "$(dirname "$APP_DST")"
# replace wholesale — cp -R over an existing bundle leaves stale
# resources and breaks `codesign --strict` on the installed copy
rm -rf "$APP_DST"
cp -R "$REPO/deploy/macos/menubar/dist/Stream Remote.app" "$APP_DST"
codesign --verify --strict "$APP_DST" >/dev/null 2>&1 || {
    echo "installed app failed signature check — not opening" >&2; exit 1; }
echo "installed $APP_DST"
open "$APP_DST" || true

TLS_ON=0
grep -q '^STREAM_REMOTE_TLS_CERT=.\+' "$ENV_FILE" \
    2>/dev/null && TLS_ON=1

cat <<NEXT

== done ==
The pairing window is open. Click "Pair phone…", scan the QR with the
Android app and approve it here on this Mac.

Phone reachability:
NEXT
if [ "$TLS_ON" = 1 ]; then
    cat <<'NEXT'
  - Direct LAN: https://<this Mac's LAN IP> — the window picks the
    LAN address and embeds the cert pin automatically. Same Wi-Fi only.
  - Tailscale instead (works over cellular too): click 'Set up
    Tailscale access' in the Stream Remote window
NEXT
else
    cat <<'NEXT'
  - Tailscale (works over cellular): click 'Set up Tailscale access'
    in the Stream Remote window
  - Direct LAN HTTPS instead: deploy/tls.sh --install-env \
      "$HOME/.config/stream-remote/controller.env" and restart:
      launchctl kickstart -k gui/$(id -u)/com.streamremote.controller
NEXT
fi
cat <<'NEXT'

Optional: desktop capture + synthesized clicks need ONE extra binary:
    deploy/macos/install-helper.sh
then grant streamremote-helper Screen Recording + Accessibility.
(Not needed for pairing or launching apps/sites.)

VLM model for unrecognized phrases (also optional):
    ollama pull ahmadwaqar/holo-3.1:4b
NEXT
