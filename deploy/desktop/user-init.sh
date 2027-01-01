#!/bin/bash
# Per-user initialization — everything that lives under $HOME and can be
# created without touching the (possibly root-owned) install payload:
# env, pairing token, TLS cert, native-messaging manifest, managed
# profile dir, autostart + menu entries. Safe on BOTH layouts:
#   source checkout   — REPO is the git/extracted tree
#   .deb install      — REPO is /opt/stream-remote (read-only payload)
# Package-level setup (venv, deps, file ownership) is install.sh's job —
# the .deb postinst already did it.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
. "$REPO/deploy/env-paths.sh"
ENV_FILE="$(sr_env_file "$REPO")"
DATA_DIR="$(sr_data_dir)"
PROFILE_DIR="$HOME/.mozilla/stream-remote-profile"
NMH="$HOME/.mozilla/native-messaging-hosts"
AUTOSTART="$HOME/.config/autostart"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

# --agent skips the extension/profile/autostart half (no managed
# Firefox on a pure agent host); --bridge (default, and what the GTK
# 'First-time setup' button wants) does it all.
MODE="bridge"
for a in "$@"; do
    case "$a" in
        --bridge|--agent) MODE="${a#--}" ;;
        *) echo "unknown flag: $a" >&2; exit 2 ;;
    esac
done

echo "== controller env =="
if [ ! -f "$ENV_FILE" ]; then
    mkdir -p "$(dirname "$ENV_FILE")" "$DATA_DIR"
    sed -e "s|__STREAM_REMOTE_ROOT__|$REPO|g" \
        -e "s|__RUNTIME_DIR__|$RUNTIME_DIR|g" \
        -e "s|__DATA_DIR__|$DATA_DIR|g" \
        "$REPO/deploy/controller.env.example" \
        > "$ENV_FILE"
    echo "STREAM_REMOTE_PERSONALITY=$MODE" >> "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "wrote $ENV_FILE"
else
    echo "controller.env already exists — leaving it ($ENV_FILE)"
fi
mkdir -p "$DATA_DIR"

echo "== pairing token =="
"$REPO/deploy/pairing.sh" || true

echo "== LAN TLS (no-tailscale path) =="
# Same decision install.sh makes: a completed or explicitly-empty TLS
# setting is an intentional loopback-only host — never expose it to LAN
# on a retry.
if grep -q '^STREAM_REMOTE_TLS_CERT=.\+' "$ENV_FILE" \
   || grep -q '^STREAM_REMOTE_TLS_CERT=$' "$ENV_FILE" \
   || grep -q '^STREAM_REMOTE_SETUP=complete' "$ENV_FILE"; then
    "$REPO/deploy/tls.sh" --show || true
else
    "$REPO/deploy/tls.sh" --install-env "$ENV_FILE"
fi
grep -q '^STREAM_REMOTE_SETUP=' "$ENV_FILE" \
    || echo "STREAM_REMOTE_SETUP=complete" >> "$ENV_FILE"

# firewalld (Fedora/RHEL default) silently drops inbound :8787 — the
# phone can never reach a LAN-HTTPS controller until the port is open.
# Offer to open it when we have a terminal + sudo; the GTK button path
# has no tty, so it only prints the note (never sudo silently).
if grep -q '^STREAM_REMOTE_TLS_CERT=.\+' "$ENV_FILE" \
   && command -v firewall-cmd >/dev/null \
   && systemctl is-active -q firewalld 2>/dev/null; then
    SR_PORT="$(grep '^STREAM_REMOTE_PORT=' "$ENV_FILE" | cut -d= -f2)"
    SR_PORT="${SR_PORT:-8787}"
    OPENED=0
    if [ -t 0 ] && command -v sudo >/dev/null; then
        echo ""
        echo "firewalld is active — the phone can't reach :$SR_PORT"
        echo "until the port is opened."
        read -r -p "open it now? (sudo firewall-cmd) [y/N]: " fw
        case "$fw" in
            y|Y|yes)
                sudo firewall-cmd --permanent \
                    --add-port="$SR_PORT/tcp" \
                    && sudo firewall-cmd --reload \
                    && { echo "port $SR_PORT/tcp opened"; OPENED=1; }
                ;;
        esac
    fi
    if [ "$OPENED" != 1 ]; then
        echo ""
        echo "NOTE: firewalld is running — open the controller port for LAN"
        echo "      pairing or the phone cannot reach this machine:"
        echo "  sudo firewall-cmd --permanent --add-port=$SR_PORT/tcp"
        echo "  sudo firewall-cmd --reload"
        echo "      (or use tailscale serve instead — no firewall change)"
        echo ""
    fi
fi

echo "== Tailscale (optional: use the remote away from home) =="
STREAM_REMOTE_ENV="$ENV_FILE" python3 "$REPO/deploy/tailscale_serve.py" \
    --offer || true

if [ "$MODE" = bridge ]; then
    echo "== native messaging manifest =="
    mkdir -p "$NMH"
    sed "s|__STREAM_REMOTE_ROOT__|$REPO|" \
        "$REPO/native-host/net.stream_remote.bridge.json" \
        > "$NMH/net.stream_remote.bridge.json"
    # payload may be read-only under /opt — perms come from the package
    chmod +x "$REPO/native-host/stream_remote_helper.py" \
             "$REPO/deploy/run-controller.sh" \
             "$REPO/deploy/run-firefox.sh" 2>/dev/null || true
    echo "installed -> $NMH/net.stream_remote.bridge.json"

    echo "== dedicated profile dir =="
    mkdir -p "$PROFILE_DIR"
    echo "profile dir: $PROFILE_DIR"

    echo "== desktop autostart entry =="
    mkdir -p "$AUTOSTART"
    sed "s|__STREAM_REMOTE_ROOT__|$REPO|" \
        "$REPO/deploy/stream-remote.desktop" \
        > "$AUTOSTART/stream-remote.desktop"
    echo "installed -> $AUTOSTART/stream-remote.desktop"
fi

echo "== setup app launcher =="
mkdir -p "$HOME/.local/share/applications"
sed "s|__STREAM_REMOTE_ROOT__|$REPO|" \
    "$REPO/deploy/stream-remote-setup.desktop" \
    > "$HOME/.local/share/applications/stream-remote-setup.desktop"
echo "installed -> ~/.local/share/applications/stream-remote-setup.desktop"

echo ""
echo "per-user init done — start the controller next:"
echo "    $REPO/deploy/run-controller.sh"
