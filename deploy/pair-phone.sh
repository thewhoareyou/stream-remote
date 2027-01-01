#!/bin/bash
# stream-remote phone pairing — the terminal half of the "Pair phone"
# desktop flow. Creates a single-use invite on the local controller,
# prints a pairing URI (QR when qrencode is available), waits for the
# phone to redeem, asks you to approve, and reports the result.
#
#   pair-phone.sh [--endpoint https://x:8787] [--ttl 120] [--label NAME]
#                 [--no-approve]    print only — you approve elsewhere
#
# The invite is single-use and expires; the permanent bearer token is
# never involved — the phone receives its own per-device credential,
# revocable via POST /v1/devices/revoke.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
. "$REPO/deploy/env-paths.sh"
TLS_DIR="$(sr_tls_dir "$REPO")"
ENDPOINT="" LABEL="" TTL="" APPROVE=1
for a in "$@"; do
    case "$a" in --no-approve) APPROVE=0 ;; esac
done
while [ $# -gt 0 ]; do
    case "$1" in
        --endpoint) ENDPOINT="$2"; shift 2 ;;
        --label)    LABEL="$2"; shift 2 ;;
        --ttl)      TTL="$2"; shift 2 ;;
        *) shift ;;
    esac
done

CTRL="$(sr_ctrl_base "$REPO")"
CACERT="$(sr_ctrl_cacert "$REPO")"
CA_ARGS=(); [ -n "$CACERT" ] && CA_ARGS=(--cacert "$CACERT")
_json() { # _json <curl-args...> — 2xx or die with the body
    local out rc
    out="$(curl -sS -m 8 "${CA_ARGS[@]:+${CA_ARGS[@]}}" \
        -o /tmp/sr-pair-$$.json -w '%{http_code}' "$@" || true)"
    cat /tmp/sr-pair-$$.json; rm -f /tmp/sr-pair-$$.json
    [ "${out:0:1}" = "2" ] && return 0 || return 1
}
_field() { python3 -c 'import json,sys;print(json.load(sys.stdin).get(sys.argv[1],""))' "$1"; }

# No --endpoint given: a Tailscale Serve route for this controller
# wins (works at home and away); otherwise fall back to LAN HTTPS.
if [ -z "$ENDPOINT" ]; then
    ENDPOINT="$(STREAM_REMOTE_ENV="$(sr_env_file "$REPO")" python3 \
        "$REPO/deploy/tailscale_serve.py" --status --json 2>/dev/null \
        | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("url") or "")
except Exception: print("")' || true)"
fi

# A ts.net endpoint is fronted by Tailscale's OWN cert — the phone must
# use normal CA verification there, not the controller's self-signed
# fingerprint (pinning it would guarantee a mismatch).
TAILNET=0
[[ "$ENDPOINT" == *".ts.net"* ]] && TAILNET=1

if [ "$TAILNET" = 0 ]; then
    [ -f "$TLS_DIR/cert.pem" ] || {
        echo "no TLS cert — run deploy/tls.sh first (the phone needs an" >&2
        echo "https endpoint; LAN pairing relies on the cert fingerprint)" >&2
        exit 1
    }
    FP="$(openssl x509 -in "$TLS_DIR/cert.pem" -noout -fingerprint -sha256 | sed 's/.*=//' | tr -d ':')"
    if [ -z "$ENDPOINT" ]; then
        # first SAN'd LAN IP the cert covers — the URL the phone can reach
        IP="$(command -v ip >/dev/null && ip -4 -o addr show scope global \
            | awk '{print $4}' | cut -d/ -f1 | head -1 \
            || ipconfig getifaddr en0 2>/dev/null || true)"
        ENDPOINT="https://${IP:-<lan-ip>}:8787"
    fi
else
    FP=""
fi
[ -n "$LABEL" ] || LABEL="$(hostname -s 2>/dev/null || hostname)"

BODY="$(python3 -c 'import json,sys;print(json.dumps({"endpoint":sys.argv[1],"fingerprint":sys.argv[2],"label":sys.argv[3]}))' "$ENDPOINT" "$FP" "$LABEL")"
[ -n "$TTL" ] && export STREAM_REMOTE_PAIR_TTL_S="$TTL" || true
RESP="$(_json -X POST "$CTRL/v1/pair/invite" -H 'content-type: application/json' -d "$BODY")" || {
    echo "controller unreachable at $CTRL — is it running?" >&2; exit 1; }
INVITE="$(printf '%s' "$RESP" | _field invite)"
URI="$(printf '%s' "$RESP" | _field uri)"
EXPIRES="$(printf '%s' "$RESP" | _field expires_in)"

echo
echo "== pair the phone =="
echo "In the app: Pair with code, then scan or paste this URI"
echo "(valid ${EXPIRES%.*}s, single use):"
echo
echo "    $URI"
echo
if command -v qrencode >/dev/null; then qrencode -t ANSIUTF8 -m 2 "$URI"; fi
echo "Endpoint: $ENDPOINT"
echo "Fingerprint: $FP"
echo

cleanup() { curl -sS -m 5 "${CA_ARGS[@]:+${CA_ARGS[@]}}" \
    -X POST "$CTRL/v1/pair/cancel" \
    -H 'content-type: application/json' \
    -d "{\"invite\":\"$INVITE\"}" >/dev/null 2>&1 || true; }
trap cleanup EXIT

echo "Waiting for the phone to redeem..."
# expires_in arrives as a float ("120.0") — bash $(( )) only takes
# integers, so truncate+validate; server expiry stays authoritative
EXP_S="${EXPIRES%.*}"
[[ "$EXP_S" =~ ^[0-9]+$ ]] || EXP_S=120
DEADLINE=$(( $(date +%s) + EXP_S ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
    P="$(_json "$CTRL/v1/pair/pending")" || { echo "controller lost"; exit 1; }
    ROW="$(printf '%s' "$P" | python3 -c 'import json,sys
pend=json.load(sys.stdin).get("pending",[])
row=[r for r in pend if r["invite_id"]==sys.argv[1]]
print(json.dumps(row[0]) if row else "")' "$INVITE")"
    [ -n "$ROW" ] && break
    sleep 1
done
if [ -z "${ROW:-}" ]; then
    echo "invite expired before the phone redeemed — run again for a new code"
    exit 1
fi
DEVICE="$(printf '%s' "$ROW" | _field device)"
echo
echo "Phone asks to pair: ${DEVICE:-unknown device}"
if [ "$APPROVE" = 1 ]; then
    read -rp "Approve? [y/N] " ANS
    if [ "$ANS" = "y" ] || [ "$ANS" = "Y" ]; then
        OK="$(curl -sS -m 8 "${CA_ARGS[@]:+${CA_ARGS[@]}}" \
            -o /tmp/sr-pair-$$.json -w '%{http_code}' \
            -X POST "$CTRL/v1/pair/approve" \
            -H 'content-type: application/json' \
            -d "{\"invite\":\"$INVITE\",\"label\":\"${DEVICE:-phone}\"}" || true)"
        if [ "$OK" = "200" ]; then
            printf '%s\n' "$(python3 -c 'import json,sys;print(json.load(sys.stdin).get("message","approved"))' < /tmp/sr-pair-$$.json)"
            echo "the phone saves its own credential now."
            trap - EXIT
        else
            echo "approve failed (HTTP $OK):"
            cat /tmp/sr-pair-$$.json; echo
            exit 1
        fi
        rm -f /tmp/sr-pair-$$.json
    else
        echo "denied — invite cancelled."; exit 1
    fi
else
    echo "(no-approve mode: approve at POST /v1/pair/approve)"; trap - EXIT
fi
