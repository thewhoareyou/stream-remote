#!/bin/bash
# stream-remote Linux install — user-level only, no sudo needed.
#
# Two personalities:
#   --bridge   managed-Firefox media bridge: native-messaging host,
#              dedicated profile, desktop autostart entry. This is the
#              Disney+/car rig — deterministic page ops through the
#              extension, plus the agent tier.
#   --agent    controller + task agent only: voice phrases escalate to
#              recipes / the VLM loop over marionette. No extension, no
#              profile management — you run a Firefox with -marionette
#              yourself (or none: recipes that need it will say so).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
PROFILE_DIR="$HOME/.mozilla/stream-remote-profile"
NMH="$HOME/.mozilla/native-messaging-hosts"
AUTOSTART="$HOME/.config/autostart"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

ROLE=""
for a in "$@"; do
    case "$a" in
        --bridge) ROLE=bridge ;;
        --agent)  ROLE=agent ;;
        *) echo "unknown flag: $a" >&2; exit 2 ;;
    esac
done
if [ -z "$ROLE" ]; then
    if [ -t 0 ]; then
        echo "Install this host as:"
        echo "  1) bridge — watch + control videos in a managed Firefox" \
             "(recommended: YouTube/Disney+, extension + native host)"
        echo "  2) agent  — controller + task agent only (minimal, no" \
             "playback buttons)"
        read -r -p "choice [1]: " c
        [ "$c" = "2" ] && ROLE=agent || ROLE=bridge
    else
        ROLE=agent
        echo "no tty — defaulting to --agent (rerun with --bridge for the media bridge)"
    fi
fi
echo "personality: $ROLE"

MISSING=""
for c in python3 openssl uuidgen; do
    command -v "$c" >/dev/null || MISSING="$MISSING $c"
done
if [ -n "$MISSING" ]; then
    echo "missing prerequisites:$MISSING" >&2
    echo "  Debian/Ubuntu/Mint: sudo apt install python3-venv openssl uuid-runtime" >&2
    exit 1
fi

if [ "$ROLE" = bridge ]; then
    echo "== native messaging manifest =="
    mkdir -p "$NMH"
    sed "s|__STREAM_REMOTE_ROOT__|$REPO|" \
        "$REPO/native-host/net.stream_remote.bridge.json" \
        > "$NMH/net.stream_remote.bridge.json"
    chmod +x "$REPO/native-host/stream_remote_helper.py" \
             "$REPO/deploy/run-controller.sh" "$REPO/deploy/run-firefox.sh"
    echo "installed -> $NMH/net.stream_remote.bridge.json"

    echo "== dedicated profile dir =="
    mkdir -p "$PROFILE_DIR"
    echo "profile dir: $PROFILE_DIR"
fi

. "$REPO/deploy/env-paths.sh"
ENV_FILE="$(sr_env_file "$REPO")"
DATA_DIR="$(sr_data_dir)"

echo "== controller env =="
FRESH_ENV=0
if [ ! -f "$ENV_FILE" ]; then
    mkdir -p "$(dirname "$ENV_FILE")" "$DATA_DIR"
    sed -e "s|__STREAM_REMOTE_ROOT__|$REPO|g" \
        -e "s|__RUNTIME_DIR__|$RUNTIME_DIR|g" \
        -e "s|__DATA_DIR__|$DATA_DIR|g" \
        "$REPO/deploy/controller.env.example" \
        > "$ENV_FILE"
    echo "STREAM_REMOTE_PERSONALITY=$ROLE" >> "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    FRESH_ENV=1
    echo "wrote $ENV_FILE"
else
    echo "controller.env already exists — leaving it ($ENV_FILE)"
fi

echo "== python venv deps =="
if [ ! -x "$REPO/.venv/bin/python" ]; then
    echo "creating $REPO/.venv"
    python3 -m venv "$REPO/.venv" || {
        echo "venv creation failed — Debian/Ubuntu/Mint needs:" >&2
        echo "    sudo apt install python3-venv" >&2
        exit 1; }
fi
"$REPO/.venv/bin/pip" install -q -r "$REPO/controller/requirements.txt"
echo "deps ok"

if [ "$ROLE" = bridge ]; then
    echo "== desktop autostart entry =="
    mkdir -p "$AUTOSTART"
    sed "s|__STREAM_REMOTE_ROOT__|$REPO|" \
        "$REPO/deploy/stream-remote.desktop" \
        > "$AUTOSTART/stream-remote.desktop"
    echo "installed -> $AUTOSTART/stream-remote.desktop"
    echo "     (controller starts with the desktop session that runs"
    echo "      run-controller.sh — tie it to your session/display setup)"
fi

echo "== setup app launcher =="
mkdir -p "$HOME/.local/share/applications"
sed "s|__STREAM_REMOTE_ROOT__|$REPO|" \
    "$REPO/deploy/stream-remote-setup.desktop" \
    > "$HOME/.local/share/applications/stream-remote-setup.desktop"
echo "installed -> ~/.local/share/applications/stream-remote-setup.desktop"
echo "     (search 'Stream Remote Setup' in the applications menu)"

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

== remaining steps ==
1. Start the controller:  deploy/run-controller.sh
   (or install a service — system template:
   deploy/stream-remote-controller.service; user-level template, no sudo:
   deploy/stream-remote-controller.user.service — needs
   'loginctl enable-linger' for boot persistence)
2. Reachable endpoint for the phone:
NEXT
if [ "$TLS_ON" = 1 ]; then
    cat <<'NEXT'
   - LAN (no tailscale): the controller serves HTTPS directly —
       https://<this machine's LAN IP>:8787
     the app shows the cert fingerprint at pairing; verify with
       deploy/tls.sh --show
   - Via tailscale instead: tailscale serve --bg --https=<PORT> \
       https+insecure://127.0.0.1:8787
NEXT
else
    cat <<'NEXT'
   - Via tailscale: tailscale serve --bg --https=<PORT> http://127.0.0.1:8787
   - Direct LAN HTTPS instead: run deploy/tls.sh --install-env \
       deploy/controller.env then restart the controller
NEXT
fi
cat <<'NEXT'
   (any other HTTPS reverse proxy / reachable base URL works too)
3. Add the host in the app: label + https endpoint + the token above.
NEXT

if [ "$ROLE" = bridge ]; then
    # Warm the managed profile now when a desktop session exists —
    # the extension loads on first launch and the bridge stays up.
    # (moonlight-headless rigs expose :99 even with no $DISPLAY)
    if [ -n "${DISPLAY:-}" ] || [ -S /tmp/.X11-unix/X99 ]; then
        echo "== managed firefox =="
        nohup "$REPO/deploy/run-firefox.sh" \
            >/tmp/stream-remote-firefox.log 2>&1 &
        echo "launched the managed Firefox (log: /tmp/stream-remote-firefox.log)"
        echo "   — sign into your services in that window; the bridge"
        echo "     connects as soon as the controller is running"
    else
        echo "== managed firefox =="
        echo "no display — run deploy/run-firefox.sh once inside the"
        echo "desktop session to finish the bridge"
    fi
    cat <<'NEXT'
Bridge host also needs:
4. (auto-launched when a display was present — otherwise above)
   Sign into your service in the managed Firefox profile.
5. Load the extension if not auto-installed (about:debugging ->
   This Firefox -> Load Temporary Add-on -> firefox/manifest.json)
6. Fill contracts/catalog.json with your series-page URLs.
7. For the VLM task tier, deploy/linux/ollama.sh installs a
   user-level Ollama (no sudo) and pulls the pointer model.
NEXT
else
    cat <<'NEXT'
Agent host notes:
4. The VLM tier needs a Firefox launched with -marionette (port 2828);
   deterministic recipes that don't need a browser work without it.
5. The VLM tier also needs a local Ollama — deploy/linux/ollama.sh
   installs it user-level (no sudo) and pulls the pointer model.
6. Phrase grammar is shared across hosts (agent/intents.py); what the
   actions can touch is marionette-scoped to that browser window.
NEXT
fi
