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

# One controller per user: lock BEFORE touching the session file or the
# bridge socket — a second launch used to rewrite the marker and the
# app would unlink the live socket path even when the TCP bind failed.
exec 9>"$RUNTIME_DIR/controller.lock"
flock -n 9 || {
    echo "another controller instance is starting — exiting" >&2
    exit 1; }

# Static config resolves early so the probe uses the right transport.
set -a
. "$REPO/deploy/env-paths.sh"
. "$(sr_env_file "$REPO")"
set +a

# Healthy controller already on the port? Leave it — don't disturb its
# session or socket. A NON-stream-remote listener is refused instead of
# being shadowed.
BASE="$(sr_ctrl_base "$REPO")"
CACERT="$(sr_ctrl_cacert "$REPO")"
PROBE="$(curl -s -m 3 ${CACERT:+--cacert "$CACERT"} "$BASE/v1/state" \
    2>/dev/null || true)"
case "$PROBE" in
    *'"status"'*) echo "controller already running on :8787"; exit 0 ;;
    "") ;;
    *) echo "port 8787 answers but is not stream-remote — refusing" >&2
       exit 1 ;;
esac

# Per-session marker: fresh every desktop start
uuidgen > "$RUNTIME_DIR/session"
export STREAM_REMOTE_SESSION="$(cat "$RUNTIME_DIR/session")"

# Publish to the session env so later-managed processes (firefox launch)
# inherit it
dbus-update-activation-environment --all 2>/dev/null || true

# Static config (sock/ledger/catalog/token hash) — already sourced
# above for the liveness probe; publish the derived values.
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
