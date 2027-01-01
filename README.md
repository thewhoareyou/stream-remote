# Stream Remote

**Turn your Android phone into a voice remote for your computer.**

Missed a line? Tap **Listen** on your phone and say **“Go back ten seconds.”** Your Linux PC rewinds the video in Firefox, so you can stay on the couch.

- **Linux**: control YouTube and Disney+ on a TV connected to your PC, or over Moonlight. Try **“Open Bluey.”**
- **Mac**: open websites and launch apps. Try **“Launch Calculator.”**

[Free and open source](https://github.com/thewhoareyou/stream-remote/blob/main/LICENSE) (MIT). No account, no API key and no cloud service: the phone talks straight to a small program on your computer. A local AI model is optional.

> **Status: beta (v0.9).** Android phone only (no iOS yet). The computer can run macOS (Apple Silicon) or Linux, tested on Linux Mint and Fedora 45. No Windows support. Please [report what breaks](https://github.com/thewhoareyou/stream-remote/issues/new).

<p align="center">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/listen.png" width="26%" alt="Tap a computer to speak a command">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/remote.png" width="26%" alt="Android playback controls with Bluey, Pause and Resume buttons">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/hosts.png" width="26%" alt="Choose a paired computer or add another host">
</p>
<p align="center"><sub>Screens from an earlier preview build. The current app looks much the same.</sub></p>

## How it works

1. You speak or tap on the phone. Android turns speech into text (on the phone, if you turn on **On-device speech**).
2. The app sends the text over HTTPS to the **controller**, a small Python service on your computer.
3. The controller matches the phrase and carries it out: on Linux, through a Firefox extension in a dedicated browser window; on a Mac, by opening the app or site.

Each phone pairs by scanning a short-lived QR code, and you approve it on the computer. After that, every phone has its own credential that you can revoke without affecting the others. On your home network, the phone pins the computer's self-signed certificate. If you use Tailscale, it uses normal certificate checks instead.

## Get started

You need an **Android 12+ phone** and a **Mac or Linux PC**. They can be on the same Wi-Fi, or anywhere if both run [Tailscale](https://tailscale.com/): the installer offers to set that up when Tailscale is connected.

### 1. Install the Android app

Download **Stream-Remote.apk** from the [latest release](https://github.com/thewhoareyou/stream-remote/releases) and open it on your phone. If Android asks, allow installs from the browser or file manager you used. Leave the app open on **Add host**.

### 2. Install on your computer

**Mac** (Apple Silicon, macOS 13+). Paste into Terminal:

```sh
curl -L https://github.com/thewhoareyou/stream-remote/releases/download/v0.9.4/stream-remote-v0.9.4.tar.gz | tar xz && stream-remote-v0.9.4/deploy/install.sh
```

Prefer not to use Terminal? [Download the release](https://github.com/thewhoareyou/stream-remote/releases/download/v0.9.4/stream-remote-v0.9.4.tar.gz), double-click it to extract, then double-click **`Install Stream Remote.command`** in the folder. The first time, macOS may ask you to install the Command Line Tools (`xcode-select --install`). When the install finishes, the controller is running and the **Stream Remote** window is open.

**Linux.** Install the prerequisites once:

```sh
# Debian, Ubuntu, Mint
sudo apt install python3-venv openssl uuid-runtime python3-gi
# Fedora
sudo dnf install python3 openssl util-linux python3-gobject
```

Then, from the desktop you want to control:

```sh
curl -L https://github.com/thewhoareyou/stream-remote/releases/download/v0.9.4/stream-remote-v0.9.4.tar.gz | tar xz && stream-remote-v0.9.4/deploy/install.sh --bridge
```

On Fedora, answer **y** when the installer offers to open the firewall port. When it finishes, the **Stream Remote Setup** window opens (it also stays in your app menu). Click **Start controller**, then **Open Firefox (managed)**. That opens the Firefox window the remote controls. Sign in to your streaming services there.

On both systems the installer prints a **pairing token** once. Save it in your password manager. You only need it for manual pairing and scripts, but it can't be shown again. You can delete the downloaded folder afterwards: the installer copies what it needs to `~/.local/share/stream-remote` (Linux) or `~/Library/Application Support/Stream Remote` (Mac).

### 3. Pair your phone

In the **Stream Remote** window (Mac) or **Stream Remote Setup** window (Linux), click **Pair phone**. A QR code appears and stays valid for about two minutes.

On the phone, tap **Pair with code** and scan it. The code already contains the computer's address and certificate fingerprint, so there's nothing to type. Then click **Approve** on the computer.

### 4. Try a command

- **Linux**: play a YouTube video in the managed Firefox window. On the phone, tap **Pause**. Then tap **Listen**, allow the microphone and say **“Resume.”**
- **Mac**: tap **Listen**, allow the microphone and say **“Launch Calculator.”**

For one-tap access, choose **Pin "Listen" shortcut** on the **Remote** tab. To keep a command as a button, tap **Save last as favorite** after running it. Favorites are stored on the computer, so every paired phone sees them. Long-press a favorite to remove it.

## Commands on Linux

| Say | What happens in Firefox |
| --- | --- |
| “Pause”, “Resume” | Pauses or resumes the video. |
| “Go back ten seconds”, “Skip ahead thirty seconds” | Jumps back 10 seconds or forward 30. |
| “Volume up”, “Volume down” | Changes the player's volume. |
| “Next episode” | Presses the player's next-episode button when there is one. |
| “Search for jazz on YouTube” | Shows results so you can choose a video. |
| “Play jazz on YouTube” | Tries to play the first result. |
| “Open Bluey” | Opens the saved Disney+ series page and tries to start or resume the show. |
| “Skip the intro”, “Skip the ad” | Presses the skip button when the player offers one. |

Disney+ needs your own subscription; sign in inside the managed Firefox window. To add a show, copy the Bluey entry in [the catalog](contracts/catalog.json), change the title, series URL and aliases, then restart the controller.

## Managing Stream Remote

**More phones.** Click **Pair phone** again for each one. To remove a phone, open the **Devices** tab (Linux) or the device list (Mac) and click **Revoke**. The other phones keep working.

**More computers.** Install on each one, then on the phone choose **Hosts → Add another host**. With several computers paired, **Listen** asks which one you mean.

**After a restart.** On a Mac, the controller starts at login. On Linux, the controller starts with your desktop session; open the managed Firefox again from **Stream Remote Setup → Open Firefox (managed)** when you want it. It isn't started automatically, so it doesn't use resources while you don't need it.

**Updating.** Run the install command for the newer release. Your pairings, certificate, token and catalog are kept.

<details>
<summary><strong>Uninstalling</strong></summary>

**Mac:**

```sh
launchctl bootout "gui/$(id -u)/com.streamremote.controller"
rm ~/Library/LaunchAgents/com.streamremote.controller.plist
rm -rf "/Applications/Stream Remote.app" "$HOME/Library/Application Support/Stream Remote"
```

**Linux:**

```sh
pkill -f 'stream-remote.*uvicorn app:app'
rm -f ~/.config/autostart/stream-remote.desktop \
      ~/.local/share/applications/stream-remote-setup.desktop \
      ~/.mozilla/native-messaging-hosts/net.stream_remote.bridge.json
rm -rf ~/.local/share/stream-remote/app ~/.mozilla/stream-remote-profile
```

If the Mac app went to `~/Applications` (accounts without admin rights), delete it there instead.

Your settings and credentials stay in `~/.config/stream-remote` and `~/.local/share/stream-remote`, so a reinstall picks up where you left off. Delete those two folders as well to remove every pairing and the certificate.

</details>

## Privacy

- Commands go from the phone straight to your computer. Nothing passes through a server run by this project.
- Android may use Google's speech service to turn your voice into text. Turn on **Remote → On-device speech** to keep recognition on the phone.
- The computer keeps command history for seven days by default. You can shorten that or turn it off under **Advanced setup → Settings**.
- The optional AI features run on your own computer through Ollama.
- Treat the pairing token like a password.

## Troubleshooting

- **Remote offline.** Check that the controller is running (the Setup window shows its status) and that the phone is on the same network. On Fedora or another system with a firewall, allow TCP port 8787. If you watch through Moonlight, use the address of the computer running Firefox.
- **Pause does nothing.** Play a video in the *managed* Firefox window, not your usual browser. If you restarted the controller, close that window and open it again. If the extension didn't load, open `about:debugging` → **This Firefox** → **Load Temporary Add-on** and pick `firefox/manifest.json` from the install folder.
- **Buttons work but speech fails.** Allow microphone access and check that your phone supports US English speech recognition. With **On-device speech** on, also check that offline English is downloaded.
- **Lost token.** Run `deploy/pairing.sh --rotate` from the install folder, restart the controller, then re-pair each phone.
- **The Setup window doesn't open on Linux.** Install `python3-gi` (Debian family) or `python3-gobject` (Fedora).
- **It did the wrong thing.** Tap **That didn't work** on the phone. To [report an issue](https://github.com/thewhoareyou/stream-remote/issues/new), include the phrase, your OS, the app version, and what you expected. Leave out tokens and other private details.

## Advanced setup

### Use it away from home with Tailscale

If Tailscale is installed and signed in on the computer, the installer asks whether paired phones should be able to reach it from anywhere. You can also click **Set up Tailscale access** in the pairing window later. Either way Stream Remote adds a [Tailscale Serve](https://tailscale.com/kb/1312/serve) route on a port nothing else uses. Your other Serve routes are left alone, and it never turns on Funnel, so the controller stays private to your tailnet.

Once the route exists, **Pair phone** puts the Tailscale address in the QR code. The phone then works at home and away, as long as Tailscale is running on both devices. To pair a phone over your home Wi-Fi instead, tick **Use home Wi-Fi address instead of Tailscale** first.

If setup stops with a message, it's usually one of these one-time fixes:

- **HTTPS isn't enabled for your tailnet.** Turn on HTTPS Certificates in the Tailscale admin console (DNS page), then try again.
- **Linux says permission denied.** Run `sudo tailscale set --operator=$USER` once, then try again.

To require a Tailscale login on every request as well, set `STREAM_REMOTE_REQUIRE_TS_LOGIN=1`. To remove the route, run `tailscale serve status` to find its port, then `tailscale serve --https=<port> off`.

<details>
<summary><strong>Moonlight and virtual desktops</strong></summary>

Sunshine and Moonlight carry the picture and sound. Commands go straight from the phone to the computer running Firefox, so Stream Remote works with or without them.

If Sunshine streams a separate Linux desktop such as display `:99`, run the controller and the managed Firefox inside that session. Set `DISPLAY=:99` and `STREAM_REMOTE_EXPECTED_DISPLAY=:99` in `controller.env` before starting the controller. Firefox needs the same display and its matching Xauthority. On a headless `:99` setup, the installer starts the managed Firefox for you.

</details>

<details>
<summary><strong>Optional local AI for on-screen tasks</strong></summary>

For phrases the remote doesn't recognize, like **“Click the first video”**, a local vision model can look at the screen and act on it. Install and start [Ollama](https://ollama.com/), then download the model:

```sh
ollama pull ahmadwaqar/holo-3.1:4b
```

The model can click, type, scroll and press keys. On Linux it's limited to the managed Firefox window. On a Mac it can use the whole desktop once you run `deploy/macos/install-helper.sh` and grant Screen Recording and Accessibility to `streamremote-helper`. It's experimental and can pick the wrong target, so watch the first few attempts.

Tasks are only allowed while the **Remote** screen is open on a phone; the permission lapses a few minutes after you leave it.

</details>

<details>
<summary><strong>Settings</strong></summary>

Edit `~/.config/stream-remote/controller.env`, then restart the controller. (Older source installs use `deploy/controller.env` or `deploy/macos/controller.env`.)

| Setting | Effect |
| --- | --- |
| `STREAM_REMOTE_LOG_UTTERANCES=0` | Stops logging phrases and task transcripts. On startup it also clears stored phrases and task text and removes saved review reports. Counts, statuses and older transcript files may remain. |
| `STREAM_REMOTE_UTTERANCE_RETENTION_S` | How long phrases are kept, in seconds (default 7 days). |
| `STREAM_REMOTE_INTERACTION_RETENTION_S` | How long interaction records are kept, in seconds (default 7 days). |
| `STREAM_REMOTE_ROUTE_RECALL=0` | Stops reusing how earlier requests were handled. |
| `STREAM_REMOTE_REVIEW=0` | Turns off the off-hours review, which suggests improvements without acting on them. |
| `STREAM_REMOTE_OLLAMA` | Model server address. Default `http://127.0.0.1:11434`. |
| `STREAM_REMOTE_MODEL` | Vision model. Default `ahmadwaqar/holo-3.1:4b`. |
| `STREAM_REMOTE_REQUIRE_TS_LOGIN=1` | Requires the Tailscale login header (Tailscale Serve only). |

</details>

<details>
<summary><strong>Manual pairing with the token</strong></summary>

In the app's **Add host**, fill in:

| Field | What to enter |
| --- | --- |
| Host name | Any label, like `Living room` |
| Server | The HTTPS address printed by `deploy/tls.sh --show`, such as `https://192.168.1.25:8787` |
| Pairing token | The token you saved during install |

Tap **Save pairing**. If asked, compare the certificate fingerprint with the one `deploy/tls.sh --show` prints, and tap **Trust & pair** only if they match.

</details>

<details>
<summary><strong>Install from a git clone</strong></summary>

A clone works the same as the release download, except it stays where you cloned it instead of being copied. You need Python 3.10+ with `venv`, OpenSSL and, on Linux, Firefox 120 or newer.

```sh
git clone https://github.com/thewhoareyou/stream-remote.git
cd stream-remote
deploy/install.sh            # Mac
deploy/install.sh --bridge   # Linux
```

On Linux you can also start things from a terminal instead of the Setup window: `deploy/run-controller.sh` starts the controller, and `deploy/run-firefox.sh` opens the managed Firefox. `deploy/pair-phone.sh` pairs a phone from the terminal on either system.

</details>

<details>
<summary><strong>Linux with your own Firefox instead of the managed one</strong></summary>

This skips the extension, so the playback buttons won't work, but phrases still reach the task agent. Install with `deploy/install.sh --agent`, then start your own Firefox with `-marionette` (port 2828). After pairing, try **“Go to YouTube.”**

</details>

<details>
<summary><strong>.deb package (Debian, Ubuntu, Mint)</strong></summary>

From a git clone, with `dpkg-deb` installed:

```sh
deploy/deb/build-deb.sh 0.1.0
sudo apt install ./dist/stream-remote_0.1.0_all.deb
systemctl --user enable --now stream-remote-controller
```

The package installs to `/opt/stream-remote` and runs the controller as a systemd user service. Each user's settings stay in their own home folder. Open **Stream Remote Setup** from the app menu and click **First-time setup**, then **Pair phone**.

</details>

<details>
<summary><strong>Build the Android app yourself</strong></summary>

Open the `android` folder in [Android Studio](https://developer.android.com/studio), install **Android SDK Platform 37** under **Tools → SDK Manager**, connect your phone with [USB debugging](https://developer.android.com/studio/run/device) and click **Run**. Or, with JDK 21 and `ANDROID_HOME` set:

```sh
cd android
./gradlew assembleDebug
```

Then install `app/build/outputs/apk/debug/app-debug.apk`. Debug builds use a different signing key from releases, so one can't update the other; uninstall first when switching (this clears saved pairings).

Maintainers: signed releases are built and checked locally, then uploaded as a GitHub draft for manual approval. See [docs/RELEASING.md](docs/RELEASING.md).

</details>
