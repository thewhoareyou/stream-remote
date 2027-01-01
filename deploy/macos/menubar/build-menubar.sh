#!/bin/bash
# Build StreamRemote.app — the menu-bar companion — into ./dist.
# Pure swiftc + hand-assembled bundle (no Xcode project): the app is a
# single SwiftUI file. Needs Xcode CLT (swiftc); target macOS 13+ for
# MenuBarExtra.
#
#   deploy/macos/menubar/build-menubar.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DIST="$HERE/dist"
APP="$DIST/StreamRemote.app"

command -v swiftc >/dev/null || {
    echo "missing swiftc — install Xcode Command Line Tools:" >&2
    echo "    xcode-select --install" >&2; exit 1; }

mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# Bundle the actuation helper when it's already built — the app isn't
# standalone without it (grants + launches go through the helper).
HELPER="$HERE/../bin/streamremote-helper"
if [ -x "$HELPER" ]; then
    cp "$HELPER" "$APP/Contents/Resources/streamremote-helper"
    echo "bundled helper -> Contents/Resources"
fi

swiftc -O -parse-as-library \
    -target arm64-apple-macosx13.0 \
    -framework SwiftUI -framework AppKit -framework CoreImage \
    -o "$APP/Contents/MacOS/StreamRemote" "$HERE/main.swift"

cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
 "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.streamremote.menubar</string>
  <key>CFBundleName</key><string>StreamRemote</string>
  <key>CFBundleExecutable</key><string>StreamRemote</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
</dict></plist>
EOF

# ad-hoc is the development signature — but it must still be a REAL
# signature: a failed codesign must never ship a silently unsigned app
codesign --sign - --force --timestamp=none "$APP"
codesign --verify --strict --verbose=2 "$APP" \
    || { echo "app failed signature verification — not installing" >&2; exit 1; }
echo "built $APP"
echo "run it:  open $APP     (menu bar, top-right)"
echo "install: cp -R $APP ~/Applications/"
