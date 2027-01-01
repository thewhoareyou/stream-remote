# Stream Remote

**An Android voice remote for the computer playing your video.**

Missed a line? Tap **Listen** on your phone and say **“Go back ten seconds.”** Firefox rewinds on the Linux PC running the show. Your video stays on the big screen.

I built Stream Remote for a Dell XPS running Linux Mint. Sunshine streams a separate desktop to Moonlight Web, and I wanted to control Firefox without reaching for a keyboard. The phone talks directly to the computer, so it works with a monitor or TV plugged into the PC too.

**Free, self-hosted and [MIT-licensed](https://github.com/thewhoareyou/stream-remote/blob/main/LICENSE).** You can run the whole setup with Android and Linux. No Mac, AI subscription or API key required. On macOS, the same remote can launch desktop apps. Add [Ollama](#optional-local-ai) on either host for tasks that need to see the screen.

[Try a command](#try-a-command) · [Set up a host](#set-up-a-host) · [Pair Android](#build-and-pair-the-android-app) · [Privacy](#privacy-and-control)

<p align="center">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/listen.png" width="26%" alt="Tap a computer to speak a command">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/remote.png" width="26%" alt="Android playback controls with Bluey, Pause and Resume buttons">
  <img src="https://raw.githubusercontent.com/thewhoareyou/stream-remote/d0e0505cff32d920fd09cbab27fb1e3dc4713b0f/docs/screenshots/hosts.png" width="26%" alt="Choose a paired computer or add another host">
  <br>
  <em>Listen, Remote and Hosts in the 0.7.2 preview. The current Android source is 0.8.7.</em>
</p>

## Try a command

On the Linux media setup, try these two requests back to back.

| Say | What to look for |
| --- | --- |
| “Search for jazz on YouTube” | Firefox opens the results and waits for you to choose. |
| “Play jazz on YouTube” | Firefox tries the first video and checks whether playback starts. |

Both work without Ollama. Once a video is playing, try **“Pause”**, **“Resume”** or **“Go back ten seconds.”**

| Say | What happens | Setup |
| --- | --- | --- |
| “Open Bluey” | Opens the saved Disney+ series page and tries to start or resume playback. | Linux media |
| “Skip the intro” | Presses the intro button when the player offers it. | Linux media |
| “Skip the ad” | Looks for an available YouTube skip button and checks whether playback resumes. | Linux media |
| “Go to YouTube” | Opens YouTube in Firefox. | Either Linux setup |
| “Launch Calculator” | Opens the installed app. | macOS |
| “Click the first video” | Uses a screenshot to find the target and click it. | Linux or macOS with a vision model |

**For a favorite show**, add its Disney+ series URL, display name and spoken aliases to [the catalog](https://github.com/thewhoareyou/stream-remote/blob/main/contracts/catalog.json). Restart the controller, then say “Open” followed by the saved title. The included example is Bluey. Streaming services still require their own accounts and access.

## Set up a host

This is a **build-from-source preview**. You need an Android 12+ phone and a Linux PC or Mac. Start on a trusted local network. Tailscale is optional.

| Choose | If you want to |
| --- | --- |
| Linux media PC | Control a playing video in Firefox on Disney+ or YouTube, with or without Moonlight. |
| Linux browser only | Use a Firefox profile you manage yourself and skip the playback buttons. |
| macOS desktop | Launch installed apps and optionally use a vision model across the desktop. |

Install Git, Python 3.10+ with `venv`, and OpenSSL on the computer you want to control. Clone the repository there.

```sh
cd "$HOME"
git clone https://github.com/thewhoareyou/stream-remote.git
cd stream-remote
```

Choose one setup below. **Save the pairing token** when the installer prints it. You’ll need it on the phone.

<details open>
<summary><strong>Linux media PC</strong> · Start here for Disney+, YouTube and Moonlight</summary>

Use Firefox 120+ and `uuidgen`. On Mint, Ubuntu or Debian, install `python3-venv` and `uuid-runtime` if needed.

Run these commands in the desktop session you want to control.

```sh
deploy/install.sh --bridge
deploy/run-controller.sh
```

Keep that terminal open. In a second terminal in the same desktop session, start the dedicated Firefox profile.

```sh
cd "$HOME/stream-remote"
deploy/run-firefox.sh
```

Open a YouTube video to test playback. For Disney+, sign in using this Firefox profile. The launcher loads the extension each time it starts.

**Using a virtual display?** For a streaming desktop on `:99`, set `DISPLAY=:99` and `STREAM_REMOTE_EXPECTED_DISPLAY=:99` in `deploy/controller.env` before starting the controller. Launch Firefox on that same display with its matching Xauthority. Use the display number from your setup.

Sunshine and Moonlight carry video and sound. Stream Remote only needs a connection from your phone to the host.

</details>

<details>
<summary><strong>Linux browser only</strong> · Firefox automation without the media buttons</summary>

Install `uuidgen`, then run the controller.

```sh
deploy/install.sh --agent
deploy/run-controller.sh
```

In another terminal, start a dedicated Firefox profile with `-marionette` enabled on port 2828. Try “Go to YouTube” after pairing. Linux automation is limited to Firefox.

</details>

<details>
<summary><strong>macOS desktop</strong> · Open apps and websites</summary>

Install Xcode Command Line Tools. Run the installer, then restart the controller so it loads the pairing and HTTPS settings.

```sh
deploy/install.sh
launchctl kickstart -k "gui/$(id -u)/com.streamremote.controller"
```

Try “Launch Calculator” after pairing. For screen-based tasks, grant Screen Recording and Accessibility to `streamremote-helper` when prompted. These permissions let it see and interact with the desktop.

</details>

## Build and pair the Android app

Build from the same checkout on a machine with JDK 21 and Android SDK platform 37. Set `JAVA_HOME` and `ANDROID_HOME` to those installations.

```sh
cd "$HOME/stream-remote/android"
./gradlew assembleDebug
```

Transfer `app/build/outputs/apk/debug/app-debug.apk` from the Android directory to your phone and install it.

1. **Find the host address.** For a fresh LAN install, run `deploy/tls.sh --show` from the repository root on the host. Note the URL and certificate fingerprint. For Tailscale Serve, use the HTTPS URL from your configured setup.
2. **Pair.** On the phone, enter the host name, HTTPS URL and pairing token. Tap **Save pairing**. If you see a fingerprint prompt, compare it with the host’s fingerprint before tapping **Trust & pair**.
3. **Try the buttons.** On a Linux media host, play a video in the managed Firefox profile. Tap **Pause**, then **Resume**. This checks the connection before you try speech.
4. **Try your voice.** Tap **Listen** and allow microphone access. With one paired host and permission granted, opening the Listen shortcut starts recording. With multiple hosts, tap the computer you want.
5. **Put it on your home screen.** Use **Pin Listen shortcut** for one-tap access.

<details>
<summary><strong>Pairing and troubleshooting</strong></summary>

- **Firefox disconnected** — Start the controller first. Check that Firefox is on the same display. If the extension did not load, open `about:debugging` → **This Firefox** → **Load Temporary Add-on** and select [firefox/manifest.json](https://github.com/thewhoareyou/stream-remote/blob/main/firefox/manifest.json).
- **Buttons work, speech doesn’t** — Check microphone permission and whether Android has an on-device recognizer for your language.
- **The wrong action ran** — Tap **That didn’t work** to flag the result. Check the screen before repeating a request. You can disable recall below.
- **Lost token** — Run `deploy/pairing.sh --rotate` on the host, restart the controller and update paired phones.
- **Using Tailscale** — Follow the host installer’s instructions for the controller’s HTTP or HTTPS configuration. Use the resulting HTTPS endpoint in the app.

</details>

## Optional local AI

For requests like “Click the first video,” install [Ollama](https://ollama.com/) on the host and pull the default vision model.

```sh
ollama pull ahmadwaqar/holo-3.1:4b
```

The agent can send your request and screenshots to the configured model, then click, type, scroll or press keys. A task can take up to ten steps. Watch the first few attempts. The model can choose the wrong target or misread what happened.

## Privacy and control

- **Speech.** Android tries on-device recognition first. To require it, switch **On-device speech** on. Otherwise Android may use a network recognizer. Stream Remote sends recognized text to the paired host.
- **Access.** Opening the app temporarily enables tasks on the selected host. Unmatched requests can reach the task agent automatically. Some built-in actions, including the optional Devin CLI integration on macOS, can run without Ollama.
- **History.** The host keeps phrases and interaction records in its database for seven days by default. It can reuse the way an earlier request was handled. A remembered choice can sometimes send a command to the wrong service. Off-hours review can produce a report of suggestions. It cannot run commands.
- **Network.** Fresh LAN installs listen on all interfaces over HTTPS. Keep the token private and use a trusted network. The app supports a PIN and biometric unlock. Streaming providers and web searches still use the internet.

<details>
<summary><strong>Host settings and architecture</strong></summary>

Edit `deploy/controller.env` on Linux or `deploy/macos/controller.env` on macOS. Restart the controller after changes.

| Setting | Effect |
| --- | --- |
| `STREAM_REMOTE_PERSONALITY` | On Linux, select `bridge` for the media setup or `agent` for browser tasks only. Use the installer to set up the matching components. |
| `STREAM_REMOTE_LOG_UTTERANCES=0` | Stops the phrase log and new agent transcripts. On startup, clears stored phrases and task text from the interaction database and removes saved review reports. Counts, statuses and older separate transcript files may remain. |
| `STREAM_REMOTE_ROUTE_RECALL=0` | Stops using previous requests to route new tasks. |
| `STREAM_REMOTE_REVIEW=0` | Disables off-hours review. |
| `STREAM_REMOTE_EXPECTED_DISPLAY=:99` | Requires the Linux bridge helper to report this X display. |
| `STREAM_REMOTE_OLLAMA` | Sets the model endpoint. Defaults to `http://127.0.0.1:11434`. |
| `STREAM_REMOTE_MODEL` | Selects the agent model. |
| `STREAM_REMOTE_UTTERANCE_RETENTION_S` | Sets how long the host keeps the raw phrase log, in seconds. |
| `STREAM_REMOTE_INTERACTION_RETENTION_S` | Sets how long the host keeps interaction records, in seconds. |
| `STREAM_REMOTE_REQUIRE_TS_LOGIN=1` | Requires a Tailscale login header when the controller is behind Tailscale Serve. Leave this off for direct LAN pairing. |

```mermaid
flowchart TD
    Phone["Android"] -->|HTTPS| Controller["Host controller"]
    Controller -->|Media commands| Extension["Linux bridge and Firefox extension"]
    Extension --> Player["Disney+ or YouTube"]
    Controller -->|Tasks| Agent["Host agent"]
    Agent -->|Linux| Firefox["Firefox"]
    Agent -->|macOS| Mac["Desktop apps and helper"]
    Agent -.->|Optional| Model["Ollama"]
```

</details>

## Help improve voice commands

If a phrase sent you to the wrong place, [open an issue](https://github.com/thewhoareyou/stream-remote/issues/new) with the exact words, your host OS and setup, app version, what you expected and what happened. If it worked once and failed later, include the preceding command too. Remove tokens, private URLs and screen contents before sharing.
