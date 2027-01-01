#!/bin/bash
# stream-remote Android release — build, sign, verify, draft.
#
#   deploy/release-android.sh --local   build + sign + verify only
#   deploy/release-android.sh --draft   same, then upload a GitHub
#                                       DRAFT release (public repo)
#
# Drafts are built from a clean snapshot of the MATCHING PUBLIC commit
# — never private source that hasn't been mirrored, never an unrelated
# branch tip. A missing production key always fails; nothing ever
# falls back to debug signing. Passwords come from the environment,
# ~/.android/stream-remote-release.properties, or a hidden prompt —
# never argv.
set -euo pipefail

MODE="${1:-}"
[ "$MODE" = "--local" ] || [ "$MODE" = "--draft" ] || {
    echo "usage: deploy/release-android.sh --local|--draft" >&2; exit 2; }

PRIVATE="$(cd "$(dirname "$0")/.." && pwd)"
PUBLIC="${STREAM_REMOTE_PUBLIC:-$HOME/Code/stream-remote-public}"
PUB_REPO="thewhoareyou/stream-remote"
KEYSTORE="${STREAM_REMOTE_KEYSTORE:-$HOME/.android/stream-remote-release.jks}"
ALIAS="stream-remote"
FP_FILE="${STREAM_REMOTE_FP_FILE:-$HOME/.android/stream-remote-release.fingerprint}"
PROPS="${STREAM_REMOTE_PROPS:-$HOME/.android/stream-remote-release.properties}"
OUT_ROOT="${STREAM_REMOTE_RELEASE_OUT:-$HOME/stream-remote-releases}"
KTS="android/app/build.gradle.kts"

say() { printf '\n== %s ==\n' "$*"; }
die() { echo "error: $*" >&2; exit 1; }

# ---------- tools ----------
JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@21}"
[ -x "$JAVA_HOME/bin/java" ] || die "java missing — set JAVA_HOME (brew install openjdk@21)"
export JAVA_HOME
ANDROID_HOME="${ANDROID_HOME:-/opt/homebrew/share/android-commandlinetools}"
[ -d "$ANDROID_HOME" ] || die "ANDROID_HOME missing — set it (brew install android-commandlinetools)"
export ANDROID_HOME
BT="$(ls -d "$ANDROID_HOME"/build-tools/*/ | sort | tail -1)"
[ -x "$BT/apksigner" ] && [ -x "$BT/zipalign" ] && [ -x "$BT/aapt" ] ||
    die "build-tools incomplete under $ANDROID_HOME — need apksigner/zipalign/aapt"
command -v python3 >/dev/null || die "python3 required for the regression suite"
if [ "$MODE" = "--draft" ]; then
    command -v gh >/dev/null || die "gh CLI required for --draft"
    gh auth status >/dev/null 2>&1 || die "gh not authenticated — run: gh auth login"
    [ -d "$PUBLIC/.git" ] || die "public mirror missing: $PUBLIC"
fi

# ---------- version + identity (from the tree being released) ----------
version_name="$(sed -n 's/^ *versionName *= *"\([^"]*\)".*/\1/p' "$PRIVATE/$KTS")"
version_code="$(sed -n 's/^ *versionCode *= *\([0-9]*\).*/\1/p' "$PRIVATE/$KTS")"
application_id="$(sed -n 's/^ *applicationId *= *"\([^"]*\)".*/\1/p' "$PRIVATE/$KTS")"
min_sdk="$(sed -n 's/^ *minSdk *= *\([0-9]*\).*/\1/p' "$PRIVATE/$KTS")"
[ -n "$version_name" ] && [ -n "$version_code" ] && [ -n "$application_id" ] ||
    die "could not read versionName/versionCode/applicationId from $KTS"
TAG="v$version_name"
OUT="$OUT_ROOT/$TAG"

# ---------- signing material (fail fast, before the build) ----------
[ -f "$KEYSTORE" ] || die "no release keystore at $KEYSTORE — run deploy/signing-setup.sh first. There is no debug-signing fallback."
if [ -z "${SR_STORE_PASS:-}" ]; then
    if [ -n "${STREAM_REMOTE_STORE_PASSWORD:-}" ]; then
        SR_STORE_PASS="$STREAM_REMOTE_STORE_PASSWORD"
        SR_KEY_PASS="${STREAM_REMOTE_KEY_PASSWORD:-$SR_STORE_PASS}"
    elif [ -f "$PROPS" ]; then
        SR_STORE_PASS="$(sed -n 's/^storePassword=//p' "$PROPS")"
        SR_KEY_PASS="$(sed -n 's/^keyPassword=//p' "$PROPS")"
    else
        read -rs -p "keystore password: " SR_STORE_PASS; echo
        read -rs -p "key password (Enter = same): " SR_KEY_PASS; echo
        SR_KEY_PASS="${SR_KEY_PASS:-$SR_STORE_PASS}"
    fi
fi
[ -n "$SR_STORE_PASS" ] || die "empty keystore password"
export SR_STORE_PASS SR_KEY_PASS

if [ -f "$FP_FILE" ]; then
    EXPECT_FP="$(tr -d '[:space:]' < "$FP_FILE" | tr '[:lower:]' '[:upper:]')"
else
    EXPECT_FP=""
    [ "$MODE" = "--draft" ] &&
        die "no recorded certificate fingerprint ($FP_FILE) — run deploy/signing-setup.sh"
    echo "note: no fingerprint record — skipping key-change detection" >&2
fi

# ---------- draft mode: the mirror must carry this exact tree ----------
BUILD_DIR="$PRIVATE"
PUBLIC_SHA=""
WORKTREE=""
cleanup() { [ -n "$WORKTREE" ] && git -C "$PUBLIC" worktree remove --force "$WORKTREE" 2>/dev/null || true; }
trap cleanup EXIT

if [ "$MODE" = "--draft" ]; then
    say "mirror check"
    [ -z "$(git -C "$PRIVATE" status --porcelain)" ] ||
        die "private tree is dirty — commit or stash first (the release must match a commit)"
    out="$(cd "$PRIVATE" && deploy/publish.sh --check 2>&1)" ||
        die "mirror check failed — run deploy/publish.sh manually"
    echo "$out" | grep -q "(mirror already in sync)" ||
        { echo "$out"; die "public mirror is behind — run: deploy/publish.sh \"pre-release sync\""; }
    git -C "$PUBLIC" fetch -q origin
    PUBLIC_SHA="$(git -C "$PUBLIC" rev-parse HEAD)"
    [ "$PUBLIC_SHA" = "$(git -C "$PUBLIC" rev-parse origin/main)" ] ||
        die "public HEAD differs from origin/main — push the mirror first"
    # Duplicate guard BEFORE building: tag or release already exists.
    [ -z "$(git -C "$PUBLIC" ls-remote --tags origin "refs/tags/$TAG")" ] ||
        die "tag $TAG already exists on the public repo — bump versionName"
    # An existing DRAFT is resumable (an interrupted upload leaves one);
    # an existing PUBLISHED release must never be touched.
    RESUME_DRAFT=0
    if gh release view "$TAG" --repo "$PUB_REPO" \
            --json isDraft,targetCommitish >/tmp/sr-rel-$$.json 2>/dev/null; then
        grep -q '"isDraft":true' /tmp/sr-rel-$$.json ||
            die "release $TAG already published — bump versionName; never overwrite a release"
        grep -q "$PUBLIC_SHA" /tmp/sr-rel-$$.json ||
            die "existing draft $TAG targets another commit — inspect it before continuing"
        RESUME_DRAFT=1
        echo "resuming existing draft $TAG"
    fi
    rm -f /tmp/sr-rel-$$.json
    echo "public target: $PUBLIC_SHA ($TAG)"
    say "clean snapshot"
    WORKTREE="$(mktemp -d /tmp/sr-release-XXXXXX)"
    git -C "$PUBLIC" worktree add --detach -f "$WORKTREE" "$PUBLIC_SHA" >/dev/null
    BUILD_DIR="$WORKTREE"
else
    say "build (local mode — private tree as-is)"
    echo "source: $(git -C "$PRIVATE" rev-parse HEAD)"
fi

say "release $version_name (code $version_code) for $application_id"

# ---------- tests ----------
say "unit + regression tests"
(cd "$BUILD_DIR" && python3 -m unittest discover -s tests) >/dev/null ||
    die "python regression suite failed"
(cd "$BUILD_DIR/android" && ./gradlew -q :app:testDebugUnitTest) ||
    die "gradle unit tests failed"

# ---------- build ----------
say "assembleRelease"
(cd "$BUILD_DIR/android" && ./gradlew -q :app:assembleRelease) ||
    die "gradle build failed"
UNSIGNED="$BUILD_DIR/android/app/build/outputs/apk/release/app-release-unsigned.apk"
[ -f "$UNSIGNED" ] || die "expected unsigned APK missing: $UNSIGNED"

mkdir -p "$OUT"
ALIGNED="$OUT/app-aligned.apk"
SIGNED="$OUT/Stream-Remote.apk"
"$BT/zipalign" -f -p 4 "$UNSIGNED" "$ALIGNED"

# ---------- sign (passwords via env:, never argv) ----------
say "sign + verify"
"$BT/apksigner" sign \
    --ks "$KEYSTORE" --ks-key-alias "$ALIAS" \
    --ks-pass "env:SR_STORE_PASS" --key-pass "env:SR_KEY_PASS" \
    --out "$SIGNED" "$ALIGNED"

VERIFY="$("$BT/apksigner" verify --verbose --print-certs "$SIGNED")"
echo "$VERIFY" | grep -q "Verified using v2 scheme" ||
    die "signature verification failed"
GOT_FP="$(echo "$VERIFY" | awk -F': ' '/certificate SHA-256 digest/ {gsub(/:/,"",$2); print toupper($2); exit}')"
[ -n "$GOT_FP" ] || die "could not read signer fingerprint"
if [ -n "$EXPECT_FP" ]; then
    [ "$GOT_FP" = "$EXPECT_FP" ] ||
        die "SIGNER MISMATCH — expected $EXPECT_FP, got $GOT_FP. Wrong key; refusing."
else
    echo "signer SHA-256: $GOT_FP (unrecorded — save this in the fingerprint file)"
fi

# ---------- artifact assertions ----------
BADGING="$("$BT/aapt" dump badging "$SIGNED")"
echo "$BADGING" | grep -q "package: name='$application_id'" ||
    die "applicationId mismatch in APK"
echo "$BADGING" | grep -q "versionCode='$version_code'" ||
    die "versionCode mismatch in APK"
echo "$BADGING" | grep -q "versionName='$version_name'" ||
    die "versionName mismatch in APK"
echo "$BADGING" | grep -q "sdkVersion:'$min_sdk'" ||
    die "minSdk mismatch in APK"
! "$BT/aapt" dump xmltree "$SIGNED" AndroidManifest.xml |
    grep -qi debuggable ||
    die "APK is debuggable — a release build must not be"
# no private config, tokens or host data may ride the artifact
SCAN="$(mktemp -d /tmp/sr-scan-XXXXXX)"
trap 'rm -rf "$SCAN"; cleanup' EXIT
unzip -qq "$SIGNED" -d "$SCAN"
if find "$SCAN" -type f -exec strings {} + 2>/dev/null |
        grep -qiE 'BEGIN [A-Z]+ PRIVATE KEY|stream-remote-release|\.jks|192\.168\.[0-9]|10\.[0-9]+\.[0-9]+\.[0-9]|172\.(1[6-9]|2[0-9]|3[01])\.[0-9]'; then
    die "APK contains host-specific/private material — inspect before release"
fi
rm -rf "$SCAN"; trap cleanup EXIT

SUM="$(shasum -a 256 "$SIGNED" | awk '{print $1}')"
printf '%s  %s\n' "$SUM" "Stream-Remote.apk" > "$SIGNED.sha256"
(cd "$OUT" && shasum -a 256 -c Stream-Remote.apk.sha256 >/dev/null) ||
    die "checksum self-verification failed"
echo "artifact : $SIGNED"
echo "checksum : $SUM"
echo "signer   : $GOT_FP"

[ "$MODE" = "--local" ] && { say "done — local build verified"; exit 0; }

# ---------- draft release ----------
say "github draft"
NOTES="$(mktemp /tmp/sr-notes-XXXXXX.md)"
cat > "$NOTES" <<EOF
## Stream Remote $version_name

Signed Android release — \`$application_id\`, version code $version_code,
min Android 12 (SDK $min_sdk).

### Install
1. Download \`Stream-Remote.apk\` to the phone (or open it there).
2. Allow "install unknown apps" for your browser/file manager if asked.
3. Pair with the controller — see the
   [setup guide](https://github.com/$PUB_REPO#readme).

### Upgrading from a debug build
An APK signed with a different key will NOT install over an existing
app — Android refuses signature changes. Uninstall the old build first
(this clears saved hosts/pairings); note host addresses and re-run
pairing.

### Verify
\`\`\`
sha256  $SUM
signer  $GOT_FP
\`\`\`
EOF

if [ "$RESUME_DRAFT" = 0 ]; then
    gh release create "$TAG" --draft --repo "$PUB_REPO" \
        --target "$PUBLIC_SHA" --title "Stream Remote $version_name" \
        --notes-file "$NOTES" >/dev/null
fi
rm -f "$NOTES"

# Upload only missing assets — a resumed draft may already hold one.
HAVE="$(gh release view "$TAG" --repo "$PUB_REPO" --json assets \
    -q '.assets[].name' || true)"
for f in "$SIGNED" "$SIGNED.sha256"; do
    echo "$HAVE" | grep -qx "$(basename "$f")" ||
        gh release upload "$TAG" "$f" --repo "$PUB_REPO" >/dev/null
done

# Verify the uploads byte-for-byte against local output (gh api works
# on draft assets where `gh release download` does not).
for f in Stream-Remote.apk Stream-Remote.apk.sha256; do
    url="$(gh release view "$TAG" --repo "$PUB_REPO" --json assets \
        -q ".assets[] | select(.name==\"$f\") | .apiUrl")"
    [ -n "$url" ] || die "asset $f missing after upload"
    gh api -H "Accept: application/octet-stream" "$url" > "/tmp/$f.dl"
    cmp -s "/tmp/$f.dl" "$OUT/$f" || die "uploaded $f differs from local"
    rm -f "/tmp/$f.dl"
done

DRAFT_URL="$(gh release view "$TAG" --repo "$PUB_REPO" --json url -q .url)"
say "draft ready for review"
echo "$DRAFT_URL"
echo "publish manually when satisfied:  gh release edit $TAG --repo $PUB_REPO --draft=false --latest"
