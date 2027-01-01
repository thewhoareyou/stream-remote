#!/bin/bash
# stream-remote macOS controller launcher — sources controller.env and
# execs uvicorn on loopback. Tailscale Serve terminates HTTPS in front.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
. "$REPO/deploy/env-paths.sh"
set -a; . "$(sr_env_file "$REPO")"; set +a
cd "$REPO/controller"
TLS_ARGS=()
if [ -n "${STREAM_REMOTE_TLS_CERT:-}" ] && [ -n "${STREAM_REMOTE_TLS_KEY:-}" ]; then
    TLS_ARGS=(--ssl-certfile "$STREAM_REMOTE_TLS_CERT"
              --ssl-keyfile "$STREAM_REMOTE_TLS_KEY")
fi
# ${arr[@]:+${arr[@]}} — bash 3.2 (macOS system bash) treats expanding an
# EMPTY array under `set -u` as unbound; the :+ guard expands to nothing.
exec "$REPO/.venv/bin/python" -m uvicorn app:app \
    --host "${STREAM_REMOTE_BIND:-127.0.0.1}" --port 8787 \
    ${TLS_ARGS[@]:+${TLS_ARGS[@]}}
