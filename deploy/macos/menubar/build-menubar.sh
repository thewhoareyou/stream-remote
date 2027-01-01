#!/bin/bash
# Build "Stream Remote.app" — the pairing/status window + menu-bar item —
# into ./dist. Pure swiftc + hand-assembled bundle (no Xcode project):
# the app is a single SwiftUI file. Needs Xcode CLT (swiftc); targets
# macOS 13+ on Apple Silicon.
#
#   deploy/macos/menubar/build-menubar.sh [version]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DIST="$HERE/dist"
APP="$DIST/Stream Remote.app"
VERSION="${1:-0.9.4}"

command -v swiftc >/dev/null || {
    echo "missing swiftc — install Xcode Command Line Tools:" >&2
    echo "    xcode-select --install" >&2; exit 1; }

rm -rf "$APP"   # stale contents (old helper bundle) must not ship
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# The actuation helper is OPTIONAL and intentionally NOT bundled:
# pairing + app launching work without it; it only adds desktop
# capture/clicks. Install it explicitly via deploy/macos/install-helper.sh.

swiftc -O -parse-as-library \
    -target arm64-apple-macosx13.0 \
    -framework SwiftUI -framework AppKit -framework CoreImage \
    -o "$APP/Contents/MacOS/StreamRemote" "$HERE/main.swift"

# The window runs deploy/tailscale_serve.py from the installed runtime
# (this tree). XML-escape the path: it may contain '&' or '<'.
RUNTIME_XML="$(cd "$HERE/../../.." && pwd | sed -e 's/&/\&amp;/g' \
    -e 's/</\&lt;/g' -e 's/>/\&gt;/g')"
cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
 "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.streamremote.app</string>
  <key>CFBundleName</key><string>Stream Remote</string>
  <key>CFBundleDisplayName</key><string>Stream Remote</string>
  <key>CFBundleExecutable</key><string>StreamRemote</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>StreamRemoteRuntime</key><string>$RUNTIME_XML</string>
</dict></plist>
EOF

# ad-hoc is the development signature — but it must still be a REAL
# signature: a failed codesign must never ship a silently unsigned app
codesign --sign - --force --timestamp=none "$APP"
codesign --verify --strict --verbose=2 "$APP" \
    || { echo "app failed signature verification — not installing" >&2; exit 1; }
echo "built $APP (v$VERSION)"
echo "run it:  open \"$APP\""
echo "install: cp -R \"$APP\" ~/Applications/"
