#!/bin/bash
# stream-remote macOS helper — builds the single TCC-granted broker
# binary and loads its LaunchAgent.
#
# The helper is the only thing that ever needs Screen Recording /
# Accessibility: it captures and injects events itself and brokers a
# narrow unix-socket protocol. Running as its own LaunchAgent makes IT
# the TCC-responsible process, so grants bind to this binary — nothing
# else inherits them.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
BIN="$REPO/deploy/macos/bin"
RUN="$REPO/run"
AGENTS="$HOME/Library/LaunchAgents"

if ! command -v swiftc >/dev/null; then
    echo "swiftc not found — install the Command Line Tools first:"
    echo "    xcode-select --install"
    exit 1
fi

mkdir -p "$BIN" "$RUN" "$AGENTS"
chmod 700 "$RUN"

echo "== build streamremote-helper =="
swiftc -O "$REPO/agent/macos_helper.swift" -o "$BIN/streamremote-helper"
# Prefer the self-signed 'streamremote-helper' cert when USABLE:
# TCC keys grants to identifier+cert, so rebuilds keep their grants.
# find-certificate alone is wrong here — it matches a cert with NO
# private key, and signing with that fails. find-identity -v only
# lists cert+key pairs that can actually sign. A clean Mac has
# neither -> ad-hoc.
if security find-identity -v -p codesigning 2>/dev/null \
        | grep -q 'streamremote-helper'; then
    codesign -s "streamremote-helper" --force \
        "$BIN/streamremote-helper"
    echo "built $BIN/streamremote-helper (cert-signed, grants persist)"
else
    codesign -s - --force "$BIN/streamremote-helper"
    echo "built $BIN/streamremote-helper (ad-hoc — grants reset on rebuild)"
fi
codesign --verify --strict --verbose=2 "$BIN/streamremote-helper" \
    >/dev/null || { echo "helper failed signature verification" >&2; exit 1; }

if [ ! -f "$RUN/helper.key" ]; then
    uuidgen | tr -d '\n' | tr 'A-Z' 'a-z' > "$RUN/helper.key"
    chmod 600 "$RUN/helper.key"
    echo "generated run/helper.key (0600)"
fi

echo "== LaunchAgent =="
sed "s|__STREAM_REMOTE_ROOT__|$REPO|g" \
    "$REPO/deploy/macos/com.streamremote.helper.plist" \
    > "$AGENTS/com.streamremote.helper.plist"
launchctl bootstrap "gui/$(id -u)" \
    "$AGENTS/com.streamremote.helper.plist" 2>/dev/null \
    || launchctl kickstart -k "gui/$(id -u)/com.streamremote.helper"
echo "installed + started com.streamremote.helper"

cat <<'NEXT'

== grants ==
One binary needs two toggles — the first status/request call can pop
the native dialogs automatically (phone: "Grant needed" button), or:
  System Settings -> Privacy & Security
  - Screen Recording: streamremote-helper
  - Accessibility:    streamremote-helper
(Rebuilding the binary changes its ad-hoc signature — re-toggle after
rebuilds.)
NEXT
