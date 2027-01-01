# Stream Remote

**Turn your Android phone into a voice remote for your computer.**

Missed a line? Tap **Listen** on your phone and say **“Go back ten seconds.”** Your Linux PC rewinds the video in Firefox, so you can stay on the couch.

- **Linux** — Control YouTube and Disney+ on a TV connected to your PC or over Moonlight. Try **“Open Bluey.”**
- **Mac** — Open websites and launch apps. Try **“Launch Calculator.”**

[Free and open source](https://github.com/thewhoareyou/stream-remote/blob/main/LICENSE). These commands work without an API key or a local AI model. Nothing goes through a cloud service of ours — the phone talks straight to your computer.

> **Status: beta (v0.9).** Android phone only (no iOS yet). The computer can run macOS or Linux (tested on Linux Mint and Fedora 45). No Windows support. Please [report what breaks](https://github.com/thewhoareyou/stream-remote/issues/new).

<p align="center">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/listen.png" width="26%" alt="Tap a computer to speak a command">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/remote.png" width="26%" alt="Android playback controls with Bluey, Pause and Resume buttons">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/hosts.png" width="26%" alt="Choose a paired computer or add another host">
</p>
<p align="center"><sub>Screens from an earlier preview build. The current app looks much the same.</sub></p>

## Get started

Pair an **Android 12+ phone** with a **Linux PC or Mac**. The phone needs to reach the computer: the same Wi-Fi works out of the box, and [Tailscale](https://tailscale.com/) works from anywhere, including mobile data.

### 1. Install the Android app

Download **Stream-Remote.apk** from the [latest release](https://github.com/thewhoareyou/stream-remote/releases) and open it on your phone. If Android asks, allow installation for the browser or file manager you downloaded with — sideloading is per-app, not a global switch.

You should see **Add host**. Leave it open.

<details>
<summary>Prefer to build it yourself? (Android Studio / Gradle)</summary>

On the computer you want to control, use [Git](https://git-scm.com/downloads) to download the project.

```sh
cd "$HOME"
git clone https://github.com/thewhoareyou/stream-remote.git
cd stream-remote
```

1. Open the project’s `android` folder in [Android Studio](https://developer.android.com/studio).
2. Under **Tools → SDK Manager**, install **Android SDK Platform 37**.
3. [Enable USB debugging and connect your phone](https://developer.android.com/studio/run/device). Select it in Android Studio and click **Run**.

Or from the terminal with JDK 21 and `ANDROID_HOME` set:

```sh
cd "$HOME/stream-remote/android"
./gradlew assembleDebug
```

Copy `app/build/outputs/apk/debug/app-debug.apk` to your phone and open it to install. Debug builds are signed with the Android debug key — they do not upgrade to or from release builds.

</details>

### 2. Start Stream Remote on your computer

**Mac — one terminal command** (no git, no account):

```sh
curl -L https://github.com/thewhoareyou/stream-remote/releases/download/v0.9.3/stream-remote-v0.9.3.tar.gz | tar xz && stream-remote-v0.9.3/deploy/install.sh
```

Or with no terminal at all: [download the source release](https://github.com/thewhoareyou/stream-remote/releases/download/v0.9.3/stream-remote-v0.9.3.tar.gz), double-click it to extract, open the folder and double-click **`Install Stream Remote.command`**. Either way the pairing window opens by itself. First time only: `xcode-select --install` for the Command Line Tools.

**Linux — one terminal command:**

```sh
curl -L https://github.com/thewhoareyou/stream-remote/releases/download/v0.9.3/stream-remote-v0.9.3.tar.gz | tar xz && stream-remote-v0.9.3/deploy/install.sh --bridge
```

Prereqs, once:

- Debian, Ubuntu, Mint: `sudo apt install python3-venv openssl uuid-runtime python3-gi`
- Fedora: `sudo dnf install python3 openssl util-linux python3-gobject`

The **Stream Remote Setup** window opens when the install finishes, and it stays in your app menu. Use its **Open Firefox (managed)** button to start the Firefox window the remote controls. On Fedora, say yes when the installer offers to open the firewall port.

Both install the controller (the program that receives your commands) and keep its data under `~/.config/stream-remote` + `~/.local/share/stream-remote`. Installing from an extracted archive relocates the runtime to the per-user data dir first, so the download folder can be deleted afterwards; a git checkout stays in place (it IS the managed location).

**Save the pairing token when it appears.** The installer prints it only once — it is the manual-entry fallback, and also the master credential for scripts.

<details>
<summary>Full per-platform details (or install from a git clone)</summary>

Both systems need Python 3.10+ with `venv` and OpenSSL.

```sh
cd "$HOME"
git clone https://github.com/thewhoareyou/stream-remote.git
cd stream-remote
```

<details open>
<summary><strong>Linux — YouTube and Disney+ in Firefox</strong></summary>

Use Firefox 120 or newer. Run these commands from the desktop you want to control. The `apt` command is for Debian, Ubuntu and Mint. On Fedora use `sudo dnf install python3 openssl util-linux python3-gobject`. On other distributions, install the equivalent packages, including `uuidgen`.

```sh
cd "$HOME/stream-remote"
sudo apt install python3-venv openssl uuid-runtime
deploy/install.sh --bridge
deploy/tls.sh --show
deploy/run-controller.sh
```

Leave this terminal open. In a second terminal on the same desktop, launch Firefox.

```sh
cd "$HOME/stream-remote"
deploy/run-firefox.sh
```

**Play a YouTube video in the window that just opened.** The launcher loads the extension in this separate Firefox profile.

</details>

<details>
<summary><strong>macOS — apps and websites</strong></summary>

Needs an Apple Silicon Mac on macOS 13+, Xcode Command Line Tools (`xcode-select --install`) and OpenSSL. Download the source release — no git needed — then run the installer from the extracted folder:

```sh
curl -LO https://github.com/thewhoareyou/stream-remote/releases/download/v0.9.3/stream-remote-v0.9.3.tar.gz
tar xzf stream-remote-v0.9.3.tar.gz
cd stream-remote-v0.9.3
deploy/install.sh
```

The installer writes the config, finishes the pairing token and TLS setup, **then** starts the controller (a single LaunchAgent, no manual restart) and builds + installs **Stream Remote.app** into `/Applications` (or `~/Applications` without admin rights) — the pairing window opens by itself. The runtime itself moves to `~/Library/Application Support/Stream Remote` during install, so the download folder can be deleted afterwards. A git checkout under `~/stream-remote` or `~/Code/stream-remote` works identically and stays in place.

To reopen the window later, click the menu-bar item or open `/Applications/Stream Remote.app`. To update, unpack a newer release and re-run `deploy/install.sh` — pairings, certificates and settings survive. To uninstall, run `launchctl bootout "gui/$(id -u)/com.streamremote.controller"` and delete `/Applications/Stream Remote.app`; removing `~/.config/stream-remote` and `~/.local/share/stream-remote` wipes credentials and pairings and is a separate, explicit choice.

The app builds **ad-hoc signed** — no paid Apple Developer account needed. It is a companion UI only: the controller still does the work and must be running. App launching works with no extra permissions; desktop capture/clicks need the optional `deploy/macos/install-helper.sh` (Screen Recording + Accessibility grants). A signed, notarized Mac download is planned for a later release — the local build is never published.

</details>
</details>

### 3. Pair and try a command

On the computer, open the pairing window and click **Pair phone**:

- **Mac** — **Stream Remote** in `/Applications`, or its menu-bar icon.
- **Linux** — **Stream Remote Setup** in your app menu.

Prefer the terminal? Run `deploy/pair-phone.sh` from the install folder. That's `~/.local/share/stream-remote/app` (Linux) or `~/Library/Application Support/Stream Remote/app` (Mac) for a download, or your git clone.

Both show a pairing URI (and a QR code) that lives for about two minutes. In the app's **Add host**, paste or scan the code and tap **Pair with code** — it already carries the computer's address and certificate fingerprint, so there is nothing else to type and no certificate prompt. Back on the computer, confirm the approval prompt. Each phone that pairs this way gets its own revocable credential; the master token is never sent.

<details>
<summary>Prefer manual entry? (the token from step 2)</summary>

In **Add host**, enter the details from step 2.

| Field | What to enter |
| --- | --- |
| Host name | Any label, like `Living room` |
| Server | The HTTPS address printed by `deploy/tls.sh --show`, e.g. `https://192.168.1.25:8787` |
| Pairing token | The token you saved |

Tap **Save pairing**. If asked, compare the certificate fingerprint with the one in your terminal. Tap **Trust & pair** only if they match.

</details>

To remove a phone later, open **Stream Remote Setup → Devices** (or the Mac menu-bar icon) and tap **Revoke** — revoking one leaves the others connected. From anywhere: `curl -X POST https://…/v1/devices/revoke -H "Authorization: Bearer <token>" -H 'content-type: application/json' -d '{"device_id":"…"}'`.

- **Linux** — Tap **Pause**. When the video stops, tap **Listen**, allow microphone access and say **“Resume.”** The video should start playing again.
- **Mac** — Tap **Listen**, allow microphone access and say **“Launch Calculator.”** Calculator should open on your Mac.

For one-tap access next time, choose **Pin "Listen" shortcut** on the **Remote** tab. To keep a command handy, tap **Save last as favorite** after running it (or type a phrase like "play jazz") — favorites appear as buttons under **Remote** and are stored on the computer, so every paired phone sees them. Long-press a favorite to remove it.

## More commands for Linux

| Say | What happens in Firefox |
| --- | --- |
| “Search for jazz on YouTube” | Shows results so you can choose a video. |
| “Play jazz on YouTube” | Tries to play the first result. |
| “Open Bluey” | Opens the saved Disney+ series page and tries to start or resume the show. |
| “Skip the intro” or “Skip the ad” | Presses the skip button when the player offers one. |

Disney+ requires your own subscription. Sign in using the Firefox window from step 2. To add a show to the catalog, copy the Bluey entry in [the catalog](https://github.com/thewhoareyou/stream-remote/blob/main/contracts/catalog.json), update the title, series URL and aliases, then restart the controller.

<details>
<summary><strong>Debian, Ubuntu, Mint — .deb package (alternative to step 2)</strong></summary>

Build and install a package instead of cloning into your home directory — needs `dpkg-deb` on the build machine:

```sh
deploy/deb/build-deb.sh 0.1.0
sudo apt install ./dist/stream-remote_0.1.0_all.deb
systemctl --user enable --now stream-remote-controller
```

The package lands in `/opt/stream-remote` (read-only); your config lives in `~/.config/stream-remote` and data in `~/.local/share/stream-remote`, so it never fights the package manager. Then open **Stream Remote Setup** from the app menu for pairing.

</details>

## Privacy

Android sends the recognized text to your computer. To keep speech recognition on your phone, turn on **Remote → On-device speech**. Otherwise Android may use a network speech service. Your computer stores command history for seven days by default. Keep your pairing token private.

## Help and optional features

<details>
<summary><strong>After a restart or with multiple computers</strong></summary>

The Linux media installer adds the controller to desktop autostart. On the next login, reopen the controlled Firefox with **Stream Remote Setup → Open Firefox (managed)** (or `deploy/run-firefox.sh` in the install folder). If your desktop skips autostart, use **Start controller** in the same window. On Mac, the controller starts at login.

To control another computer, set it up using step 2, then select **Hosts → Add another host** on your phone. With multiple computers paired, **Listen** asks you to tap the one you want.

</details>

<details>
<summary><strong>Pairing, playback or voice isn’t working</strong></summary>

- **Remote offline** — Check that the controller is running and the phone can reach the computer. If several addresses appear, use the one on your phone’s network. Use the computer’s address even if you watch through Moonlight.
- **Lost token** — From the project folder, run `deploy/pairing.sh --rotate`, restart the controller and update each paired phone.
- **Pause does nothing** — Play one video in the Firefox window opened by `deploy/run-firefox.sh`. If you restarted the controller, close that window and launch it again. If the extension failed to load, open `about:debugging` → **This Firefox** → **Load Temporary Add-on** and select `firefox/manifest.json` in the project.
- **Buttons work but speech fails** — Allow microphone access and check that Android supports US English speech recognition. With **On-device speech** enabled, check for offline language support too.
- **Wrong action** — Tap **That didn’t work** to flag the result. To [report an issue](https://github.com/thewhoareyou/stream-remote/issues/new), include the phrase, OS, app version, expected result and actual result. Remove tokens and private details.

</details>

<details>
<summary><strong>Moonlight, a virtual desktop or Tailscale</strong></summary>

Sunshine and Moonlight carry video and audio. Your phone sends commands directly to the computer running Firefox. Stream Remote works without either streaming tool.

If Sunshine streams a separate Linux desktop, run both launchers inside that session. For display `:99`, set `DISPLAY=:99` and `STREAM_REMOTE_EXPECTED_DISPLAY=:99` in your `controller.env` (in `~/.config/stream-remote/`, or `deploy/` on older installs) before starting the controller. Firefox needs the same display and its matching Xauthority.

For Tailscale Serve, follow the installer’s final instructions for your controller’s HTTP or HTTPS settings. Use the resulting HTTPS address in **Server**. A fresh local install listens on all interfaces on port 8787. Keep it on a trusted network.

</details>

<details>
<summary><strong>Optional local AI for screen controls</strong></summary>

To try **“Click the first video”**, install and start [Ollama](https://ollama.com/) on the computer and download the vision model.

```sh
ollama pull ahmadwaqar/holo-3.1:4b
```

The model sees screenshots and can click, type, scroll and press keys. On Linux it controls Firefox. On macOS it can interact with the desktop once you grant Screen Recording and Accessibility to `streamremote-helper`. Watch the first few attempts because it can pick the wrong target.

Opening the remote temporarily enables tasks on the selected computer. Unrecognized phrases can reach the task agent automatically. Some actions, including the optional Devin CLI integration on macOS, run without Ollama.

</details>

<details>
<summary><strong>History, remembered commands and other settings</strong></summary>

Edit `controller.env` — it lives at `~/.config/stream-remote/controller.env` (older source installs keep `deploy/controller.env` / `deploy/macos/controller.env`). Restart the controller after changes.

| Setting | Effect |
| --- | --- |
| `STREAM_REMOTE_LOG_UTTERANCES=0` | Stops new phrase and agent transcript logs. On startup, clears stored phrases and task text from the database and removes saved review reports. Counts, statuses and older separate transcript files may remain. |
| `STREAM_REMOTE_ROUTE_RECALL=0` | Stops reusing how previous requests were handled. |
| `STREAM_REMOTE_REVIEW=0` | Turns off the off-hours review, which suggests improvements without executing them. |
| `STREAM_REMOTE_UTTERANCE_RETENTION_S` | Sets phrase retention in seconds. |
| `STREAM_REMOTE_INTERACTION_RETENTION_S` | Sets interaction retention in seconds. |
| `STREAM_REMOTE_OLLAMA` | Selects the model server. Defaults to `http://127.0.0.1:11434`. |
| `STREAM_REMOTE_MODEL` | Selects the vision model. |
| `STREAM_REMOTE_REQUIRE_TS_LOGIN=1` | Requires the Tailscale login header when using Tailscale Serve. Leave off for direct pairing. |

</details>

<details>
<summary><strong>Linux with your own Firefox profile</strong></summary>

For browser automation without playback buttons, use this setup in place of the Linux commands in step 2. Install `uuidgen` and the other prerequisites first.

```sh
cd "$HOME/stream-remote"
deploy/install.sh --agent
deploy/tls.sh --show
deploy/run-controller.sh
```

Start a separate Firefox profile with `-marionette` on port 2828. After pairing, try **“Go to YouTube.”**

</details>

<details>
<summary><strong>Releasing the Android app (maintainer)</strong></summary>

Signed releases are built and verified locally, then uploaded to a
GitHub **draft** for manual approval — see [docs/RELEASING.md](docs/RELEASING.md).

</details>

