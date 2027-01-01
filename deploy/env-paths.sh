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
             "$repo/deploy/controller.env"; do
        if [ -f "$c" ]; then echo "$c"; return; fi
    done
    echo "$xdg"   # canonical target when nothing exists yet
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
