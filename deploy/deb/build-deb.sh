#!/bin/bash
# Build stream-remote_<ver>_all.deb — run on Debian/Ubuntu/Mint.
#
#   deploy/deb/build-deb.sh [version]
#
# Layout installed by the package:
#   /opt/stream-remote/            code (controller, agent, deploy, …)
#   /usr/lib/systemd/user/         per-user controller unit
#   /usr/share/applications/       'Stream Remote Setup' desktop entry
#   /usr/bin/stream-remote-setup   launcher for the GTK setup app
# Runtime state is per-user via XDG (see deploy/env-paths.sh): config in
# ~/.config/stream-remote, data in ~/.local/share/stream-remote — the
# package itself is read-only after install.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
VER="${1:-0.1.0}"
OUT="$REPO/dist"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

command -v dpkg-deb >/dev/null || {
    echo "needs dpkg-deb (Debian/Ubuntu/Mint): sudo apt install dpkg" >&2
    exit 1; }

OPT="$STAGE/opt/stream-remote"
mkdir -p "$OPT" "$STAGE/DEBIAN" "$OUT" \
    "$STAGE/usr/lib/systemd/user" \
    "$STAGE/usr/share/applications" \
    "$STAGE/usr/bin"

# ---- payload: the code tree, minus dev junk ----
for d in controller agent contracts deploy native-host firefox; do
    [ -d "$REPO/$d" ] && cp -a "$REPO/$d" "$OPT/"
done
rm -rf "$OPT/.venv" "$OPT/deploy/tls" "$OPT/deploy/deb" \
       "$OPT"/controller/requests.db
find "$OPT" \( -name '__pycache__' -o -name '*.pyc' -o -name 'controller.env' \) \
    -exec rm -rf {} + 2>/dev/null || true

# ---- systemd user unit ----
sed "s|__STREAM_REMOTE_ROOT__|/opt/stream-remote|g" \
    "$REPO/deploy/stream-remote-controller.user.service" \
    > "$STAGE/usr/lib/systemd/user/stream-remote-controller.service"

# ---- desktop entry + launcher for the setup app ----
cat > "$STAGE/usr/share/applications/stream-remote-setup.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Stream Remote Setup
Comment=Pair a phone and manage paired devices
Exec=/opt/stream-remote/deploy/desktop/stream-remote-setup.py
Icon=preferences-system-network
Categories=Settings;Network;
EOF
cat > "$STAGE/usr/bin/stream-remote-setup" <<'EOF'
#!/bin/bash
exec /opt/stream-remote/deploy/desktop/stream-remote-setup.py "$@"
EOF
chmod 755 "$STAGE/usr/bin/stream-remote-setup" \
    "$OPT/deploy/desktop/stream-remote-setup.py"

# ---- DEBIAN metadata ----
cat > "$STAGE/DEBIAN/control" <<EOF
Package: stream-remote
Version: $VER
Section: utils
Priority: optional
Architecture: all
Maintainer: Stream Remote <noreply@localhost>
Depends: python3 (>= 3.10), python3-venv, openssl, uuid-runtime | util-linux
Recommends: python3-gi, python3-qrcode, qrencode, firefox | firefox-esr
Description: Phone-controlled remote for this desktop
 Voice + button remote: pairs an Android phone with this computer over
 HTTPS (cert-pinned LAN, or tailscale). The 'Pair phone' flow runs from
 Stream Remote Setup; the controller runs as a systemd --user service.
EOF

# postinst: user-level venv for the controller (apt can't satisfy the
# pinned deps; pip needs network — warn clearly if it can't reach PyPI).
cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/bash
set -e
if [ ! -x /opt/stream-remote/.venv/bin/python ]; then
    python3 -m venv /opt/stream-remote/.venv 2>/dev/null || true
fi
if [ -x /opt/stream-remote/.venv/bin/pip ]; then
    /opt/stream-remote/.venv/bin/pip install -q \
        -r /opt/stream-remote/controller/requirements.txt 2>/dev/null \
        || echo "stream-remote: venv deps failed — run:" \
                "/opt/stream-remote/.venv/bin/pip install -r" \
                "/opt/stream-remote/controller/requirements.txt" >&2
else
    echo "stream-remote: could not create /opt/stream-remote/.venv —" \
         "install python3-venv and rerun configure" >&2
fi
chmod -R a+rX /opt/stream-remote
exit 0
EOF
chmod 755 "$STAGE/DEBIAN/postinst"

DEB="$OUT/stream-remote_${VER}_all.deb"
dpkg-deb --build --root-owner-group "$STAGE" "$DEB"
echo "built $DEB"
echo "install: sudo apt install $DEB"
echo "then (as the desktop user): open 'Stream Remote Setup' ->"
echo "  First-time setup -> Start controller -> Pair phone"
