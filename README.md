# Stream Remote

**Talk to your phone. Control your computer.**

Stream Remote turns your Android phone into a voice remote for **Firefox on Linux** or **desktop apps on macOS**. It’s free, open source, and self-hosted. No Mac, subscription, or AI API key required.

Missed a line while watching a show through Moonlight? Tap **Listen** on your phone and say **“Go back ten seconds.”** Firefox rewinds the show on your Linux PC. Your keyboard can stay in the other room.

**Local AI is optional.** Playback controls work without a model. For requests like “Click the first video,” run a vision model on your own computer with [Ollama](#optional-local-ai).

[Voice commands](#voice-commands) · [Set up your computer](#setup) · [Build the Android app](#android-app) · [Privacy](#privacy-and-control)

<p align="center">
  <img src="docs/screenshots/remote.png" width="26%" alt="Android remote with microphone, Bluey, Pause and Resume buttons">
  <img src="docs/screenshots/listen.png" width="26%" alt="Listen screen with a large tap target for the media PC">
  <img src="docs/screenshots/hosts.png" width="26%" alt="Hosts screen for choosing or adding a computer">
  <br>
  <em>Remote, Listen and Hosts in the Android app (0.7.2).</em>
</p>

## Voice commands

| Say this on Android | What the computer does | Where it works |
| --- | --- | --- |
| “Open Bluey” | Finds the show in your catalog and tries to start or resume it | Linux media bridge |
| “Pause” or “Resume” | Controls the current video | Linux media bridge |
| “Go back ten seconds” | Rewinds the current video | Linux media bridge |
| “Skip the intro” | Presses the skip control when it appears | Linux media bridge |
| “Show me jazz on YouTube” | Searches YouTube and tries the first video result | Linux Firefox |
| “Launch Spotify” | Opens the installed app | macOS |
| “Click the first video” | Uses a screenshot to locate the target and click it | Linux Firefox or macOS with Ollama |

The Linux media bridge currently supports **Disney+ in Firefox**. Edit [the show catalog](contracts/catalog.json) to add a series URL, the title shown on the page, and spoken aliases. Restart the controller after editing. Streaming services still require their own accounts and access.

In 0.8.0, Android treats “open” and “play” as show requests. Use **“Launch”** for Mac apps and **“Show me … on YouTube”** for YouTube searches.

## Setup

**0.8.0 is a preview you build from source.** You need an Android 12+ phone and one computer you want to control. On that computer, install Git, Python 3 with `venv`, and OpenSSL. Start on a trusted local network. Tailscale is optional.

```sh
cd "$HOME"
git clone https://github.com/thewhoareyou/stream-remote.git
cd stream-remote
```

Choose **one** setup below. Save the pairing token printed by the installer. It appears once. Keep the controller running while you pair.

<details>
<summary><strong>Linux media PC</strong> · Disney+ playback, Sunshine and Moonlight</summary>

Use this mode for a Linux desktop or a dedicated streaming session. It needs Firefox 120+ and `uuidgen`. On Mint, Ubuntu or Debian, the packages for the Python environment and UUID tool are `python3-venv` and `uuid-runtime`.

```sh
deploy/install.sh --bridge
deploy/run-controller.sh
```

Run the controller in the desktop session you want to control. In a second terminal in that session, start the managed Firefox profile and sign in to Disney+.

```sh
cd "$HOME/stream-remote"
deploy/run-firefox.sh
```

The launcher loads the extension on startup. If it fails, use Firefox’s `about:debugging` → **This Firefox** → **Load Temporary Add-on** and select [firefox/manifest.json](firefox/manifest.json).

For a virtual display such as `:99`, set `DISPLAY=:99` and `STREAM_REMOTE_EXPECTED_DISPLAY=:99` in `deploy/controller.env` before starting the controller. Use the matching display and Xauthority when launching Firefox manually.

Sunshine and Moonlight handle the picture and sound. Stream Remote sends commands directly to the computer. The same setup works with Moonlight Web or a screen plugged into the PC.

</details>

<details>
<summary><strong>Linux browser control</strong> · Use Firefox without the Disney+ extension</summary>

This mode needs `uuidgen` and a Firefox instance with Marionette enabled. Use a dedicated Firefox profile for automation. Start the controller, then launch that profile with `-marionette` in another terminal.

```sh
deploy/install.sh --agent
deploy/run-controller.sh
```

Try **“Go to YouTube”** once paired. This mode omits the media buttons. Linux automation stays inside Firefox.

</details>

<details>
<summary><strong>macOS desktop</strong> · Launch apps and control the screen</summary>

Install Xcode Command Line Tools first. Run the installer, then restart the controller to load the pairing token and HTTPS settings.

```sh
deploy/install.sh
launchctl kickstart -k "gui/$(id -u)/com.streamremote.controller"
```

Try **“Launch Calculator”** once paired. For screen-based tasks, enable Screen Recording and Accessibility for `streamremote-helper` when prompted. The helper can see and interact with the desktop.

</details>

### Android app

Build from the same repository on a computer with JDK 21 and Android SDK platform 37. Set `JAVA_HOME` and `ANDROID_HOME` to your local installations.

```sh
cd "$HOME/stream-remote/android"
./gradlew assembleDebug
```

Install `app/build/outputs/apk/debug/app-debug.apk` on your phone. For a fresh LAN installation, run `deploy/tls.sh --show` from the repository root on the computer you want to control.

1. In **Hosts**, add a computer with a name, its HTTPS address and the pairing token.
2. Compare the certificate fingerprint on the phone with the one printed on the computer. If they match, tap **Trust & pair**.
3. Tap **Listen** and allow microphone access. With one computer paired, a fresh launch starts listening. With several, tap the computer you want.
4. Use **Pin Listen shortcut** to reach the microphone from your home screen.

<details>
<summary>Pairing screenshots and troubleshooting</summary>

<p align="center">
  <img src="docs/screenshots/tofu.png" width="30%" alt="Confirm the computer's certificate fingerprint before pairing">
  <img src="docs/screenshots/command-result.png" width="30%" alt="The remote reports that Firefox is disconnected">
</p>

- **Lost token** — Run `deploy/pairing.sh --rotate` on the host, restart the controller, and update any paired phones.
- **Firefox disconnected** — Start the controller first, then the managed Firefox profile on the same display. Check that the extension loaded.
- **Remote offline for one phrase** — Try a known command. In 0.8.1+ an unknown title reports its real rejection reason; in 0.8.0 it can look like a connection failure.
- **Using Tailscale** — Follow the installer’s instructions for your controller’s HTTP or HTTPS configuration. Pair using the resulting HTTPS address.

</details>

## Optional local AI

Run [Ollama](https://ollama.com/) on the computer you control and download the [default vision model](https://ollama.com/ahmadwaqar/holo-3.1:4b).

```sh
ollama pull ahmadwaqar/holo-3.1:4b
```

For a request like “Click the first video,” the agent sends a screenshot and your request to the configured model. It can click, type, scroll and press keys. It stops after at most ten steps. The model can choose the wrong target or misread the result, so try it on a screen you can watch.

## Privacy and control

- **Speech** — Turn on **On-device speech** in Android to require local recognition. Otherwise the system recognizer may use the network. The app sends recognized text to the paired computer.
- **Tasks** — Unmatched speech can reach the task agent automatically. Opening the app temporarily enables tasks on the active host. Selecting another host for a voice command can enable that host too. Built-in actions, including the optional Devin CLI integration on macOS, can run without Ollama.
- **Data** — The host logs recognized phrases by default. `STREAM_REMOTE_LOG_UTTERANCES=0` turns off the SQLite phrase log. The agents can still write separate task logs. Web searches and other online actions contact their respective services.
- **Access** — Use trusted computers and protect the pairing token. The app supports an optional PIN and biometric unlock. Fresh LAN installs serve HTTPS on all interfaces.

<details>
<summary><strong>How it works</strong> · Architecture and host settings</summary>

```mermaid
flowchart TD
    Phone["Android phone"] -->|HTTPS| Controller["Host controller"]
    Controller -->|Media command| Bridge["Native messaging bridge"]
    Bridge --> Extension["Firefox extension"]
    Extension --> Player["Disney+ player"]
    Controller -->|Voice task| Agent["Host agent"]
    Agent -->|Linux| Browser["Firefox via Marionette"]
    Agent -->|macOS| Desktop["Desktop apps and helper"]
    Agent -.->|Optional| Model["Ollama"]
```

The [Android app](android/) sends commands to a [FastAPI controller](controller/). Media requests carry IDs so the controller can match replies and look up a previous result. The [native host](native-host/) connects the controller to the [Firefox extension](firefox/). The [agents](agent/) share a phrase parser and use different controls on each OS.

Host configuration lives in `deploy/controller.env` on Linux and `deploy/macos/controller.env` on macOS. Restart the controller after edits.

| Setting | Purpose |
| --- | --- |
| `STREAM_REMOTE_PERSONALITY` | Advertise Linux media controls with `bridge` or browser tasks only with `agent` |
| `STREAM_REMOTE_EXPECTED_DISPLAY` | Require the native helper to report the intended X display |
| `STREAM_REMOTE_OLLAMA` | Model endpoint, defaulting to `http://127.0.0.1:11434` |
| `STREAM_REMOTE_MODEL` | Model name used by the agent |
| `STREAM_REMOTE_UTTERANCE_RETENTION_S` | Age threshold for phrase cleanup at controller startup, seven days by default |
| `STREAM_REMOTE_REQUIRE_TS_LOGIN=1` | Require the Tailscale login header behind Tailscale Serve |

</details>

## Help improve voice commands

Did Stream Remote misunderstand you? [Open an issue](https://github.com/thewhoareyou/stream-remote/issues/new) with the phrase, your host OS, the app version, and what you expected to happen. Leave out tokens and private screen content.

[MIT license](LICENSE)
