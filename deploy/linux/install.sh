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
    if command -v apt >/dev/null; then
        echo "  sudo apt install python3-venv openssl uuid-runtime" >&2
    elif command -v dnf >/dev/null; then
        echo "  sudo dnf install python3 openssl util-linux" >&2
    elif command -v pacman >/dev/null; then
        echo "  sudo pacman -S python openssl util-linux" >&2
    elif command -v zypper >/dev/null; then
        echo "  sudo zypper install python3 openssl util-linux" >&2
    fi
    exit 1
fi

. "$REPO/deploy/env-paths.sh"

# An extracted archive is transient — relocate the runtime to the
# persistent per-user dir BEFORE anything references the source path.
# A git checkout stays put (it IS the managed location).
RUNTIME="$(sr_runtime_dir "$REPO")"
if [ "$RUNTIME" != "$REPO" ]; then
    echo "== runtime =="
    mkdir -p "$RUNTIME"
    for d in controller agent deploy native-host firefox; do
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

echo "== python venv deps =="
if ! "$REPO/.venv/bin/python" -c 'pass' 2>/dev/null; then
    # missing OR stale/partial (a venv copied across machines keeps
    # absolute shebangs and fails exec — always rebuild)
    rm -rf "$REPO/.venv"
    python3 -m venv "$REPO/.venv" || {
        echo "venv creation failed" >&2
        if command -v apt >/dev/null; then
            echo "    sudo apt install python3-venv" >&2
        elif command -v dnf >/dev/null; then
            echo "    sudo dnf install python3" >&2
        fi
        exit 1; }
fi
"$REPO/.venv/bin/pip" install -q -r "$REPO/controller/requirements.txt"
echo "deps ok"

# All per-user state (env, token, TLS, NMH, profile, autostart, menu
# entry) is one code path shared with the .deb's First-time setup —
# deploy/desktop/user-init.sh.
. "$REPO/deploy/env-paths.sh"
ENV_FILE="$(sr_env_file "$REPO")"
"$REPO/deploy/desktop/user-init.sh" "--$ROLE"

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
   - Via Tailscale instead (works away from home): click 'Set up
     Tailscale access' in the Stream Remote Setup window
NEXT
else
    cat <<'NEXT'
   - Via Tailscale: click 'Set up Tailscale access' in the Stream
     Remote Setup window
   - Direct LAN HTTPS instead: run deploy/tls.sh --install-env \
       deploy/controller.env then restart the controller
NEXT
fi
cat <<'NEXT'
   (any other HTTPS reverse proxy / reachable base URL works too)
3. Add the host in the app: label + https endpoint + the token above.
NEXT

if [ "$ROLE" = bridge ]; then
    # Auto-launch only on the headless :99 rig — there the managed
    # Firefox IS the product. On a real desktop a resident second
    # browser (plus helper respawns while the controller is down)
    # burns idle CPU; start it on demand from the setup window's
    # 'Open Firefox (managed)' button or deploy/run-firefox.sh.
    if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ] \
       && [ -S /tmp/.X11-unix/X99 ]; then
        echo "== managed firefox =="
        nohup "$REPO/deploy/run-firefox.sh" \
            >/tmp/stream-remote-firefox.log 2>&1 &
        echo "launched the managed Firefox on :99"
        echo "   (log: /tmp/stream-remote-firefox.log)"
    else
        echo "== managed firefox =="
        echo "not launched — start it when you need the bridge:"
        echo "  setup window 'Open Firefox (managed)' button, or"
        echo "  deploy/run-firefox.sh inside the desktop session"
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

# Same UX as the macOS install: end with the setup window open when a
# desktop session exists (DISPLAY on X11, WAYLAND_DISPLAY on Wayland,
# moonlight rigs' :99). Headless installs skip it — the menu entry is
# already installed for later.
if [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ] \
   || [ -S /tmp/.X11-unix/X99 ]; then
    nohup python3 "$REPO/deploy/desktop/stream-remote-setup.py" \
        >/tmp/stream-remote-setup.log 2>&1 &
    echo ""
    echo "opened the Stream Remote Setup window — use it to start the"
    echo "controller and pair your phone (log: /tmp/stream-remote-setup.log)"
fi
