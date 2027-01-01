# Releasing the Android app

Signed APKs are built on the Mac, drafted to GitHub, and published
manually after review. Everything stops at a **draft release** — the
human approves before anything goes public.

## One-time setup

```sh
deploy/signing-setup.sh
```

Run it in your own terminal. `keytool` prompts for passwords directly;
they are never echoed, logged, or written to any repository. It:

- creates `~/.android/stream-remote-release.jks` (RSA-4096, alias
  `stream-remote`, 50-year validity, org `Stream Remote`), **or** asks
  to reuse a key already present — it never overwrites one;
- records the certificate SHA-256 fingerprint to
  `~/.android/stream-remote-release.fingerprint` — future releases
  compare against it, so a wrong key fails loudly;
- optionally stores passwords in
  `~/.android/stream-remote-release.properties` (mode 600) for
  one-command releases; skipping means each release prompts hidden.

**Backup the keystore now** — the setup script prints the exact
`openssl enc` commands and a verification step. An encrypted backup
belongs off-machine, with the keystore password stored separately. A
lost key means existing installs can never be upgraded: Android
refuses signature changes and users must uninstall (losing pairings).

Record the certificate fingerprint here after setup (public data — the
same fingerprint ships inside every APK):

    release certificate SHA-256: 4517B43A6A44A35923465640FD6DB6799500A9689B287D8D106219C5BEE00E0C

## Making a release

1. Bump `versionCode` (+1 every release) and `versionName` in
   `android/app/build.gradle.kts`. The tag is `v<versionName>`.
2. Commit and mirror: `deploy/publish.sh "pre-release sync"`.
   `--draft` refuses to run against a stale mirror or dirty tree.
3. `deploy/release-android.sh --draft` — runs tests, builds from a
   clean snapshot of the matching public commit, signs, verifies the
   fingerprint, checksums, uploads APK + `.sha256`, and prints the
   draft URL.
4. Review the draft on GitHub — download the APK, `shasum -a 256` it
   against `Stream-Remote.apk.sha256`, install on a test device.
5. Publish: **Draft → Edit → Publish release** (or
   `gh release edit v0.9.0 --repo thewhoareyou/stream-remote
   --draft=false --latest`).

`--local` runs the same build+sign+verify against the private checkout
with no GitHub changes — use it to validate before drafting.

Artifacts land outside both repos:
`~/stream-remote-releases/v<versionName>/Stream-Remote.apk[.sha256]`.

## What the checks catch

- missing keystore or passwords — stops before building (never debug
  signing);
- `apksigner verify` failure, or signer fingerprint ≠ the recorded one;
- package/versionCode/versionName/minSdk mismatched with the source;
- `android:debuggable` set, or private-looking strings (key material,
  LAN addresses) inside the APK;
- public mirror behind the private HEAD, dirty private tree,
  duplicate tag, or an already-published release — all stop the upload.

## If an upload dies partway

The draft is left unpublished — GitHub never exposes a half release.
Re-run `deploy/release-android.sh --draft`: it detects the existing
draft (same target commit), uploads only the missing assets,
re-verifies bytes and prints the URL again. If it reports the draft
targets a different commit, inspect that draft on GitHub before
proceeding — do not bump versions to dodge it.

## After publishing the first release

1. Verify from a signed-out session:
   `curl -LO https://github.com/thewhoareyou/stream-remote/releases/latest/download/Stream-Remote.apk`
   and check it against the published `.sha256`.
2. Add the download badge near the top of `README.md` and publish the
   mirror — the badge link is only valid once `latest` exists:

   ```markdown
   [![Download Android APK](https://img.shields.io/badge/Download-Android_APK-3DDC84?style=for-the-badge&logo=android&logoColor=white)](https://github.com/thewhoareyou/stream-remote/releases/latest/download/Stream-Remote.apk)
   ```

3. Keep the developer build instructions in their collapsible section —
   they remain the path for anyone without the APK.

## Device verification still needed per release

- Fresh install + pairing on a real Android 12+ phone.
- Upgrade install over a build signed with the same key — saved hosts,
  pairings and preferences must survive.
- Linux playback buttons and macOS app launching on the released APK.

## Optional follow-up

A manual **Check for updates** button comparing the installed version
with the latest public release — no polling, no telemetry. Defer until
the first release is out.
