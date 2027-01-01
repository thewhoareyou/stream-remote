#!/bin/bash
# stream-remote signing setup — ONE-TIME, interactive. Run it in your
# own terminal: keytool prompts for passwords itself, so they never
# touch argv, shell history, logs or this script.
#
#   deploy/signing-setup.sh
#
# Creates ~/.android/stream-remote-release.jks (alias stream-remote,
# RSA-4096, 50-year validity) — or offers to reuse the key already
# there. It never overwrites, replaces or regenerates an existing
# keystore. Also records the certificate's SHA-256 fingerprint so
# deploy/release-android.sh can detect an unexpected key change.
set -euo pipefail

KEYSTORE="${STREAM_REMOTE_KEYSTORE:-$HOME/.android/stream-remote-release.jks}"
ALIAS="stream-remote"
PROPS="$HOME/.android/stream-remote-release.properties"
FP_FILE="$HOME/.android/stream-remote-release.fingerprint"

keytool_bin() {
    if command -v keytool >/dev/null 2>&1; then
        echo keytool
    elif [ -x /opt/homebrew/opt/openjdk@21/bin/keytool ]; then
        echo /opt/homebrew/opt/openjdk@21/bin/keytool
    elif [ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/keytool" ]; then
        echo "$JAVA_HOME/bin/keytool"
    else
        echo "keytool not found — install a JDK (e.g. brew install openjdk@21)" >&2
        exit 1
    fi
}
KEYTOOL="$(keytool_bin)"

fingerprint() {
    "$KEYTOOL" -list -v -keystore "$KEYSTORE" -alias "$ALIAS" 2>/dev/null |
        awk -F'SHA256: ' '/SHA256:/ {gsub(/:/, "", $2); print $2; exit}'
}

echo "== stream-remote release signing setup =="
echo "keystore : $KEYSTORE"
echo "alias    : $ALIAS"
echo

if [ -f "$KEYSTORE" ]; then
    echo "A release keystore already exists. It will NOT be replaced."
    FP="$(fingerprint || true)"
    if [ -n "$FP" ]; then
        echo "existing certificate SHA-256:"
        echo "  $FP"
    else
        echo "(could not read the alias — check that alias '$ALIAS' exists:"
        echo "  $KEYTOOL -list -v -keystore \"$KEYSTORE\")"
    fi
    echo
    read -r -p "Reuse this key for all future releases? [y/N] " ans
    case "$ans" in
        y|Y|yes) ;;
        *) echo "Stopped. Move the old keystore aside yourself if you" \
                "really intend to create a new key — Android updates" \
                "signed by a different key will not install over the" \
                "old app."; exit 1 ;;
    esac
else
    mkdir -p "$(dirname "$KEYSTORE")"
    chmod 700 "$(dirname "$KEYSTORE")"
    echo "Creating a new RSA-4096 key, valid 50 years."
    echo "keytool will now prompt for a keystore password and key"
    echo "password directly — they are never echoed or logged."
    echo
    "$KEYTOOL" -genkeypair -v \
        -keystore "$KEYSTORE" -alias "$ALIAS" \
        -keyalg RSA -keysize 4096 -validity 18250 \
        -dname "O=Stream Remote"
    chmod 600 "$KEYSTORE"
    echo
    echo "keystore written: $KEYSTORE (mode 600, owner-only)"
fi

FP="$(fingerprint || true)"
[ -n "$FP" ] || { echo "could not read fingerprint back" >&2; exit 1; }
printf '%s\n' "$FP" > "$FP_FILE"
chmod 600 "$FP_FILE"
echo
echo "certificate SHA-256 (recorded to $FP_FILE):"
echo "  $FP"
echo "Paste the same fingerprint into docs/RELEASING.md so the public"
echo "record of the release key lives in the repo."

# Non-interactive release runs need the passwords somewhere. Storing
# them in a 0600 file under ~/.android keeps them out of both repos;
# declining means release-android.sh prompts hidden, every run.
echo
read -r -p "Store the passwords in $PROPS for one-command releases? [y/N] " ans
case "$ans" in
    y|Y|yes)
        read -rs -p "keystore password: " p1; echo
        read -rs -p "key password (Enter = same as keystore): " p2; echo
        { printf 'storePassword=%s\n' "$p1"
          printf 'keyPassword=%s\n' "${p2:-$p1}"
        } > "$PROPS"
        chmod 600 "$PROPS"
        echo "wrote $PROPS (mode 600)"
        ;;
    *) echo "Skipped — release-android.sh will prompt each run." ;;
esac

cat <<EOF

== done ==

Backup — encrypt a copy and keep it OFF this machine, with the
keystore password stored separately from the backup passphrase:

  openssl enc -aes-256-cbc -pbkdf2 -salt \\
      -in "$KEYSTORE" -out "$HOME/stream-remote-release.jks.enc"
  # verify the backup round-trips BEFORE deleting anything:
  openssl enc -d -aes-256-cbc -pbkdf2 \\
      -in "$HOME/stream-remote-release.jks.enc" | shasum -a 256
  shasum -a 256 "$KEYSTORE"   # compare — the digests must differ only
                              # in that the backup output is the raw jks

If the keystore is ever lost, updates signed by a new key will NOT
install over existing installs — users would have to uninstall (and
lose pairings) first. Guard it.

Next: deploy/release-android.sh --local
EOF
