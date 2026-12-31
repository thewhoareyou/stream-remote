#!/bin/bash
# stream-remote pairing — generate a phone bearer token and install its
# sha256 into this host's controller.env. The raw token prints ONCE;
# only its hash is stored. Re-run with --rotate to revoke the phone
# (old tokens stop working the moment the new hash lands).
#
#   pairing.sh [--rotate] [--macos|--linux]
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"

ROTATE=0
ENV_FILE=""
for a in "$@"; do
    case "$a" in
        --rotate) ROTATE=1 ;;
        --macos)  ENV_FILE="$REPO/deploy/macos/controller.env" ;;
        --linux)  ENV_FILE="$REPO/deploy/controller.env" ;;
        *) echo "unknown flag: $a" >&2; exit 2 ;;
    esac
done
if [ -z "$ENV_FILE" ]; then
    for c in "$REPO/deploy/macos/controller.env" \
             "$REPO/deploy/controller.env"; do
        if [ -f "$c" ]; then ENV_FILE="$c"; break; fi
    done
fi
if [ -z "$ENV_FILE" ]; then
    case "$(uname -s)" in
        Darwin) ENV_FILE="$REPO/deploy/macos/controller.env" ;;
        *)      ENV_FILE="$REPO/deploy/controller.env" ;;
    esac
fi
[ -f "$ENV_FILE" ] || { echo "no controller.env — run deploy/install.sh first"; exit 1; }

if [ "$ROTATE" = 0 ] && grep -q '^STREAM_REMOTE_TOKEN_HASH=.\+' "$ENV_FILE"; then
    echo "token already set in $ENV_FILE — use --rotate to replace it"
    exit 0
fi

_token() {
    if command -v uuidgen >/dev/null; then uuidgen | tr 'A-Z' 'a-z'
    elif [ -r /proc/sys/kernel/random/uuid ]; then cat /proc/sys/kernel/random/uuid
    else python3 -c 'import uuid;print(uuid.uuid4())'; fi
}
_sha256() {
    if command -v sha256sum >/dev/null; then sha256sum
    elif command -v shasum >/dev/null; then shasum -a 256
    else python3 -c 'import hashlib,sys;print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest(),"-")'; fi
}

TOKEN="$(_token)"
HASH="$(printf '%s' "$TOKEN" | _sha256 | cut -d' ' -f1)"

if grep -q '^STREAM_REMOTE_TOKEN_HASH=' "$ENV_FILE"; then
    sed -i.bak "s|^STREAM_REMOTE_TOKEN_HASH=.*|STREAM_REMOTE_TOKEN_HASH=$HASH|" "$ENV_FILE"
    rm -f "$ENV_FILE.bak"
else
    echo "STREAM_REMOTE_TOKEN_HASH=$HASH" >> "$ENV_FILE"
fi

cat <<EOF

== pair the phone ==
Token (shown once — put this in the app's Add Host screen):
    $TOKEN

Endpoint is this host's HTTPS URL — pick your transport:
  LAN:       run deploy/tls.sh — self-signed cert, serves
             https://<lan-ip>:8787; the app pins the cert at pairing
             (no tailscale needed — same-Wi-Fi installs)
  tailscale: tailscale serve --bg --https=<PORT> http://127.0.0.1:8787
             then https://<machine>.<tailnet>.ts.net:<PORT>
  or any HTTPS reverse proxy — the app needs an https:// base URL
  that reaches the controller port (8787).

Then restart the controller so it reloads the hash.
EOF
