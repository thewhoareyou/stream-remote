# stream-remote

**Point your phone at a computer and tell it what to do.** "Pause."
"Watch The Office." "Play MrBeast on YouTube." Buttons for the everyday
stuff, your voice for everything else — and it verifies each action
actually landed instead of just hoping.

Built for screens you can't comfortably touch: a headless PC pushing a
show to the TV over Sunshine → Moonlight, a desktop streamed to a Tesla's
browser with moonlight-web, a Mac across the house. The streaming side
is whatever you already run — this is the missing remote for it.

## Why you'd want it

- **Typing on a streamed screen is miserable** — gamepad keyboards,
  laggy touch, or no input path at all in some clients. Talking to the
  phone in your pocket isn't.
- **"Search YouTube for X" is ~5 fragile UI steps** — new tab, find the
  box, type, submit, click the right result. stream-remote shortcuts the
  shapes it knows and verifies the ones it has to work out.
- **It's yours** — no cloud, no account, no subscription, nothing
  phoning home. When a command needs a model to figure out where to
  click, it uses a small vision model running on the host itself.

## What it's like to use

An Android app: play/pause/resume/details buttons, a hold-to-talk mic,
and a Hosts screen if you run more than one machine. You say or tap a
thing; the phone tells the host; you get back what *actually* happened —
"paused", "opened YouTube, clicking result 2", "couldn't find the
player" — not a blind OK.

Things people say to it:

| You say | What happens |
|---|---|
| `pause` / `resume` | deterministic op on the active player |
| `watch The Office` | resolved against your own catalog on the host |
| `play MrBeast on youtube` | opens YouTube search, clicks and verifies playback |
| `search for tonight's nba scores` | opens the results page, picks the right hit |
| `open spotify` / `open slack` | launches apps on the desktop (macOS) |
| anything else | a local VLM looks at the screen and clicks — bounded steps, verified after each action |

Missed phrases get logged host-side so the grammar evolves toward how
you actually talk.

<p align="center">
  <img src="docs/screenshots/remote.png" width="230" alt="Remote — buttons and mic"/>
  <img src="docs/screenshots/listen.png" width="230" alt="Listen — tap to record"/>
  <img src="docs/screenshots/hosts.png" width="230" alt="Hosts — paired machines"/>
</p>

<p align="center">
  <img src="docs/screenshots/tofu.png" width="300" alt="Trust & pair — self-signed cert fingerprint"/>
  <img src="docs/screenshots/command-result.png" width="300" alt="A command reports what actually happened"/>
</p>

*Real captures, not mockups: the remote screen, tap-to-talk listen,
per-host management, the trust-on-first-use cert dialog you get on a
plain LAN (no tailscale needed), and an honest result — that host had no
managed browser connected, and the app says so.*

## Set up (~10 minutes)

```bash
# on each machine you want to control:
git clone <this repo> && cd stream-remote
deploy/install.sh        # detects OS; Linux asks bridge vs agent
deploy/pairing.sh        # prints a pairing token once
```

Then in the app: **Add host** → the `https://<ip>:8787` it prints +
the token → **Trust & pair**. Done.

**No Tailscale required.** The installer generates a self-signed cert;
the phone pins it at pairing (trust-on-first-use — the cert *is* the
identity). Tailscale Serve works too if you want to reach a host from
outside the house, and any other HTTPS front is fine — the app just
needs an `https://` base URL per host.

## What you need

- A machine to control: Linux (headless or desktop — the "bridge"
  personality manages its own Firefox; "agent" is the lighter install)
  or macOS.
- Python 3 and openssl on the host — the installer puts everything else
  in a venv. macOS also needs Xcode Command Line Tools (it builds a
  small signed helper for the vision tier).
- An Android 12+ phone. Build the APK in `android/` with
  `JAVA_HOME=<jdk21> ANDROID_HOME=<sdk> ./gradlew assembleDebug`
  (any JDK 17+ + Android SDK cmdline-tools works; output lands in
  `app/build/outputs/apk/debug/`).
- Optional: [Ollama](https://ollama.com) with a pointer VLM
  (`ollama pull ahmadwaqar/holo-3.1:4b`) for freeform voice commands.
  Without it, every deterministic command and recipe still works.

## Honest limitations

- Ships with a Disney+ page adapter as the concrete streaming example;
  your catalog of shows (titles + spoken aliases) lives on the host in
  `contracts/catalog.json`.
- The vision tier is a 4B local model — it's genuinely good at "click
  the thing on screen" but it judges its own verification and can be
  confidently wrong; it can't replan mid-task.
- Linux `--bridge` was built for a headless-XFCE rig; on a regular
  desktop the `--agent` personality is the tested path.

---

## Under the hood

```mermaid
flowchart TD
    Phone["📱 Android app<br/>voice + buttons + host list"]
    Controller["controller/<br/>FastAPI — auth, dedup, SQLite ledger<br/>/v1/commands · /v1/task · /v1/task/progress"]
    Native["native-host/<br/>stdlib relay: native messaging ↔ JSON lines"]
    Firefox["firefox/ extension<br/>owns one managed tab; verified page adapter"]
    Display["🖥️ managed tab<br/>on the streaming display"]
    Agent["agent/<br/>intents.py grammar → recipes →<br/>local-VLM click loop (bounded, verified)"]

    Phone -- "HTTPS + bearer token<br/>(LAN pinned cert or Tailscale)" --> Controller
    Controller -- "unix socket" --> Native
    Native --> Firefox --> Display
    Controller -. "phrase has no known op" .-> Agent
    Agent -. "marionette (Linux) /<br/>signed helper (macOS)" .-> Firefox
```

Deterministic ops (`pause`, `resume`, `watch <title>`, `details`) are
verified against the page — the adapter reports `unsupported` rather
than guessing. The VLM loop on Linux can only touch the managed browser
window (marionette-scoped); on macOS it goes through a signed
`streamremote-helper` broker so only that binary needs OS privacy
grants.

### Repo layout

- `contracts/` — command/result JSON schemas + show catalog (lives on
  the host; the phone only sends title ids)
- `controller/` — FastAPI app; unix-socket bridge; SQLite ledger;
  session-marker + peer-UID + enrollment checks
- `native-host/` — stdlib-only relay + native messaging manifest
- `firefox/` — MV2 extension: connectNative lifecycle, managed-tab
  ownership, page adapter
- `agent/` — `intents.py` shared utterance→intent grammar;
  `agent.py` (Linux marionette executors), `macos_agent.py` (desktop:
  `open`/apps/`devin` CLI + helper-brokered VLM tier)
- `android/` — the app: pairing (TOFU cert pinning), buttons, Listen,
  per-host management, optional PIN + fingerprint gate
- `deploy/` — `install.sh` OS dispatcher, `pairing.sh`, `tls.sh`,
  platform installers, service templates (`*.service` + `*.user.service`)

### Security posture

- Controller binds loopback by default (LAN mode binds the interface
  with its own TLS); every endpoint requires a bearer token — only its
  sha256 lives on the host.
- Extension sees only catalog-resolved URLs; the phone never sends
  URLs, selectors, or code.
- One in-flight browser action; replay-safe request ids; 10s freshness
  window; no queuing.
- Agent hands are scoped: marionette to the managed window on Linux,
  the signed helper on macOS. Verification runs after every action.
- `deploy/controller.env`, the request ledger, `.venv/`, and `dist/`
  are gitignored. No secrets in the tree.
- The app's PIN is a casual-access gate (salted sha256); real secrets —
  host tokens — are AES/GCM-encrypted under AndroidKeyStore.
- Browser replies are bound to the request that asked for them — a late
  or foreign reply can't land as someone else's result.
- While the app is open it arms only the selected host's task tier;
  other paired machines stay disarmed. A task to an unarmed host is
  refused — arming is the deliberate act.

### Host knobs (`deploy/controller.env`)

- `STREAM_REMOTE_PERSONALITY` — `bridge` (managed-browser ops) or
  `agent` (task agent only); decides what `/v1/state` advertises so the
  app hides buttons a host can't honor.
- `STREAM_REMOTE_LOG_UTTERANCES=0` — opt out of storing heard phrases
  (the phrase-evolution loop loses data but transcripts aren't kept).
- `STREAM_REMOTE_UTTERANCE_RETENTION_S` — how long logged utterances
  are kept in seconds (default 7 days); the request ledger itself
  prunes after 24h.
- `STREAM_REMOTE_EXPECTED_DISPLAY` — require the browser's session to
  be on this X display (e.g. `:99`), so a browser on the wrong session
  can't claim the bridge.
- `STREAM_REMOTE_REQUIRE_TS_LOGIN=1` — additionally require the
  `Tailscale-User-Login` header `tailscale serve` injects (default off
  so plain-LAN/TLS pairing works).
- On the phone, "On-device speech" refuses the networked recognizer —
  voice never leaves the device when the on-device engine is missing.

## License

MIT — see [LICENSE](LICENSE).
