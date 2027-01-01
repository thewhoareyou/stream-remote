#!/bin/bash
# Path resolution shared by deploy scripts — source, don't execute.
# Canonical locations are per-user XDG dirs so a packaged install never
# mutates /opt and two login users keep separate pairings/state.
# Existing source-checkout installs keep working: a legacy repo-side
# controller.env or deploy/tls/ cert wins over a fresh XDG location.

sr_config_dir() {
    echo "${XDG_CONFIG_HOME:-$HOME/.config}/stream-remote"
}

sr_data_dir() {
    echo "${XDG_DATA_HOME:-$HOME/.local/share}/stream-remote"
}

# First existing candidate wins; with no env file at all, prints the
# canonical XDG path (callers decide whether to create it).
sr_env_file() {
    local repo="$1"
    if [ -n "${STREAM_REMOTE_ENV:-}" ]; then
        echo "$STREAM_REMOTE_ENV"; return
    fi
    local xdg="$(sr_config_dir)/controller.env"
    for c in "$xdg" \
             "$repo/deploy/macos/controller.env" \
             "$repo/deploy/controller.env" \
             "$HOME/stream-remote/deploy/macos/controller.env" \
             "$HOME/Code/stream-remote/deploy/macos/controller.env" \
             "$HOME/stream-remote/deploy/controller.env"; do
        if [ -f "$c" ]; then echo "$c"; return; fi
    done
    echo "$xdg"   # canonical target when nothing exists yet
}

# Where the installed RUNTIME lives. A git checkout is already a
# persistent, managed location — keep the tree in place. An extracted
# archive (Downloads/, /tmp) is transient: installers relocate the
# payload here so autostart/NMH/venv paths survive deleting the download.
sr_runtime_dir() {
    local repo="$1"
    if [ -n "${STREAM_REMOTE_RUNTIME:-}" ]; then
        echo "$STREAM_REMOTE_RUNTIME"; return
    fi
    if [ -d "$repo/.git" ]; then echo "$repo"; return; fi
    case "$(uname -s)" in
        Darwin) echo "$HOME/Library/Application Support/Stream Remote/app" ;;
        *)      echo "$(sr_data_dir)/app" ;;
    esac
}

# TLS dir: an existing repo-side cert stays where it is (controller.env
# already points at it); otherwise the XDG data dir.
sr_tls_dir() {
    local repo="$1"
    if [ -f "$repo/deploy/tls/cert.pem" ]; then
        echo "$repo/deploy/tls"
    else
        echo "$(sr_data_dir)/tls"
    fi
}

# ---- local controller transport (ONE source of truth) ----
# The LAN install serves HTTPS on 8787 (STREAM_REMOTE_TLS_*), the
# tailscale-fronted install serves plain HTTP on loopback. Desktop
# tools must speak whichever the env file configures or a live
# controller reads as offline.
sr_ctrl_base() {            # -> http(s)://127.0.0.1:8787
    local env; env="$(sr_env_file "$1")"
    [ -f "$env" ] && . "$env" 2>/dev/null || true
    if [ -n "${STREAM_REMOTE_TLS_CERT:-}" ]; then
        echo "https://127.0.0.1:${STREAM_REMOTE_PORT:-8787}"
    else
        echo "http://127.0.0.1:${STREAM_REMOTE_PORT:-8787}"
    fi
}

# CA bundle path for the self-signed cert — verify it, don't skip it.
sr_ctrl_cacert() {
    local env; env="$(sr_env_file "$1")"
    [ -f "$env" ] && . "$env" 2>/dev/null || true
    if [ -n "${STREAM_REMOTE_TLS_CERT:-}" ] && \
       [ -f "${STREAM_REMOTE_TLS_CERT:-}" ]; then
        echo "$STREAM_REMOTE_TLS_CERT"
    fi
}
