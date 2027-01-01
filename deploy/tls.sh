#!/bin/bash
# stream-remote LAN TLS — generate a self-signed cert so the controller
# can serve HTTPS directly (no tailscale / reverse proxy needed).
# The phone pins the certificate fingerprint at pairing (trust-on-first-
# use), so the cert itself is the identity — CA trust is not involved.
#
#   deploy/tls.sh            generate cert+key into deploy/tls/
#   deploy/tls.sh --show     just print the fingerprint + endpoint hint
#   deploy/tls.sh --install-env <controller.env>
#                            also write STREAM_REMOTE_BIND/TLS_* vars
#                            (installers only, on fresh env files — an
#                            existing tailscale front end is untouched;
#                            with TLS on, tailscale upstream becomes
#                            https+insecure://127.0.0.1:8787)
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
. "$REPO/deploy/env-paths.sh"
TLS_DIR="$(sr_tls_dir "$REPO")"
CERT="$TLS_DIR/cert.pem"
KEY="$TLS_DIR/key.pem"

_fingerprint() {
    openssl x509 -in "$CERT" -noout -fingerprint -sha256 \
        | sed 's/.*=//'
}

_ips() {
    # best-effort LAN IPs for SANs + the endpoint hint
    if command -v ip >/dev/null; then
        ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1
    elif command -v ipconfig >/dev/null; then
        for i in $(ipconfig getiflist 2>/dev/null); do
            ipconfig getifaddr "$i" 2>/dev/null
        done
    fi | grep -v '^127\.' | sort -u
}

if [ "${1:-}" != "--show" ]; then
    mkdir -p "$TLS_DIR"
    chmod 700 "$TLS_DIR"
    if [ -f "$CERT" ] && [ -f "$KEY" ]; then
        echo "cert already exists — $TLS_DIR (delete to regenerate)"
    else
        HOST="$(hostname -s 2>/dev/null || hostname)"
        SAN="DNS:$HOST,DNS:$HOST.local,DNS:localhost,IP:127.0.0.1"
        for ip in $(_ips); do SAN="$SAN,IP:$ip"; done
        openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
            -subj "/CN=stream-remote" -addext "subjectAltName=$SAN" \
            -keyout "$KEY" -out "$CERT" 2>/dev/null
        chmod 600 "$KEY"
        echo "generated self-signed cert -> $TLS_DIR"
    fi
fi

if [ -f "$CERT" ]; then
    if [ "${1:-}" = "--install-env" ]; then
        if ! grep -q '^STREAM_REMOTE_TLS_CERT=.\+' "${2:-}" 2>/dev/null; then
            cat >> "$2" <<EOF
STREAM_REMOTE_BIND=0.0.0.0
STREAM_REMOTE_TLS_CERT=$CERT
STREAM_REMOTE_TLS_KEY=$KEY
EOF
            echo "TLS enabled in $2 (bind 0.0.0.0 — token-gated)"
        fi
    else
        echo
        echo "cert fingerprint (the app shows this at pairing — verify it):"
        echo "    $(_fingerprint)"
        echo
        echo "serve TLS by adding to controller.env:"
        echo "    STREAM_REMOTE_BIND=0.0.0.0"
        echo "    STREAM_REMOTE_TLS_CERT=$CERT"
        echo "    STREAM_REMOTE_TLS_KEY=$KEY"
        echo "then restart the controller. Phone endpoint:"
        for ip in $(_ips); do echo "    https://$ip:8787"; done
    fi
fi
