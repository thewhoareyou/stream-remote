#!/bin/bash
# Package the managed-Firefox extension.
#
#   deploy/firefox-pack.sh           build dist/stream-remote-unsigned.xpi
#   deploy/firefox-pack.sh --lint    also run web-ext lint (if available)
#   deploy/firefox-pack.sh --sign    Mozilla-sign via web-ext
#                                    (needs AMO_JWT_ISSUER/AMO_JWT_SECRET
#                                    in the environment — never stored)
#
# Signing produces a .xpi Firefox accepts permanently — no more
# temporary-addon install each launch. The signed artifact goes to
# dist/signed/. Get API creds at addons.mozilla.org -> API Keys; the
# channel is 'unlisted' (self-distributed, not on AMO).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$REPO/firefox"
OUT="$REPO/dist"
MODE="build"
for a in "$@"; do
    case "$a" in
        --lint) MODE=lint ;;
        --sign) MODE=sign ;;
        *) echo "unknown flag: $a" >&2; exit 2 ;;
    esac
done

[ -f "$SRC/manifest.json" ] || { echo "no $SRC/manifest.json" >&2; exit 1; }
mkdir -p "$OUT"

XPI="$OUT/stream-remote-unsigned.xpi"
rm -f "$XPI"
(cd "$SRC" && zip -qr "$XPI" . -x '.*' -x '__MACOSX/*')
echo "packed -> $XPI"

if [ "$MODE" = "lint" ] || [ "$MODE" = "sign" ]; then
    if ! command -v web-ext >/dev/null; then
        echo "web-ext not installed (npm i -g web-ext) — skipping lint" >&2
    else
        web-ext lint --source-dir "$SRC" || {
            echo "lint failed — fix before shipping" >&2; exit 1; }
    fi
fi

if [ "$MODE" = "sign" ]; then
    [ -n "${AMO_JWT_ISSUER:-}" ] && [ -n "${AMO_JWT_SECRET:-}" ] || {
        echo "signing needs AMO_JWT_ISSUER + AMO_JWT_SECRET env vars" >&2
        echo "(addons.mozilla.org -> Developer Hub -> API Keys)" >&2
        exit 1; }
    command -v web-ext >/dev/null || {
        echo "needs web-ext: npm i -g web-ext" >&2; exit 1; }
    web-ext sign --source-dir "$SRC" --channel unlisted \
        --api-key "$AMO_JWT_ISSUER" --api-secret "$AMO_JWT_SECRET" \
        --artifacts-dir "$OUT/signed"
    echo "signed xpi in $OUT/signed — load once per profile via" \
         "about:addons (gear) -> Install Add-on From File"
fi
