#!/bin/bash
# stream-remote session entrypoint — runs INSIDE the :99 XFCE session
# (xfce autostart). Creates the per-session marker, publishes it to the
# session environment so managed launches inherit it, then execs the
# controller.
set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/stream-remote"

mkdir -p "$RUNTIME_DIR"
chmod 700 "$RUNTIME_DIR"

# Per-session marker: fresh every desktop start
uuidgen > "$RUNTIME_DIR/session"
export STREAM_REMOTE_SESSION="$(cat "$RUNTIME_DIR/session")"

# Publish to the session env so later-managed processes (firefox launch)
# inherit it
dbus-update-activation-environment --all 2>/dev/null || true

# Static config (sock/ledger/catalog/token hash) — XDG path first,
# legacy repo-side controller.env still honored.
set -a
. "$REPO/deploy/env-paths.sh"
. "$(sr_env_file "$REPO")"
set +a
export STREAM_REMOTE_SOCK="$RUNTIME_DIR/bridge.sock"
export STREAM_REMOTE_SESSION
export STREAM_REMOTE_LEDGER STREAM_REMOTE_CATALOG STREAM_REMOTE_TOKEN_HASH

cd "$REPO/controller"
TLS_ARGS=()
if [ -n "${STREAM_REMOTE_TLS_CERT:-}" ] && [ -n "${STREAM_REMOTE_TLS_KEY:-}" ]; then
    TLS_ARGS=(--ssl-certfile "$STREAM_REMOTE_TLS_CERT"
              --ssl-keyfile "$STREAM_REMOTE_TLS_KEY")
fi
exec "$REPO/.venv/bin/python" -m uvicorn app:app \
    --host "${STREAM_REMOTE_BIND:-127.0.0.1}" --port 8787 "${TLS_ARGS[@]}"
