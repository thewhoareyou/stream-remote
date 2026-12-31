# stream-remote

Voice and button remote for a Disney+ tab running in a managed Firefox on a
headless Linux display, streamed to wherever you watch it (built for a
Sunshine → Moonlight → car-display rig, but the streaming side is your
business — this repo is the control plane).

An Android phone talks to a FastAPI controller over Tailscale HTTPS. The
controller relays commands over a unix socket to a Firefox extension, which
acts on the page through a DOM adapter — every action is identity-checked
and verified before it reports success. Phrases that miss the known-ops
table escalate to an agent: deterministic recipes first, then a bounded
local-VLM point-and-click loop driven through marionette.

```
Phone (press-to-record voice / buttons)
   │  Tailscale HTTPS, tailnet identity + bearer token
   ▼
controller/        FastAPI on 127.0.0.1 — auth, dedup, SQLite ledger,
   │               utterance log, /v1/commands · /v1/task · /v1/task/progress
   │  unix socket
   ▼
native-host/       stdlib relay: Firefox native messaging ↔ newline JSON
   │
   ▼
firefox/           MV2 extension — owns one managed tab; Disney+ adapter
   │               (content script) acts only on verified page elements
   ▼
Disney+ tab on the streaming display

missed phrase ──▶ agent/  recipes ("open X", "play X on youtube")
                  else: screenshot → local VLM → trusted marionette
                  click → verify-goal → repeat (bounded steps + time)
```

## Ops

Deterministic, verified: `watch <title>` (catalog-resolved), `pause`,
`resume`, `details`. The adapter prefers real media elements over empty
player shells and only clicks controls it can identify by stable
attributes — it reports `unsupported` rather than guessing.

Escalated tasks: recipes handle known shapes without a model; anything
else runs the VLM loop (Ollama, `ahmadwaqar/holo-3.1:4b` by default) with
a verify-goal call after each action. The loop can only touch the managed
browser window — marionette can't actuate anything outside it.

Every recognized phrase is logged host-side (matched or missed) so the
phrase table can evolve toward how people actually talk.

## Layout

- `contracts/` — command/result JSON schemas + show catalog (catalog lives
  on the host; the phone only sends title ids)
- `controller/` — FastAPI app; unix-socket bridge; SQLite ledger;
  session-marker + peer-UID + enrollment checks
- `native-host/` — stdlib-only relay + native messaging manifest
- `firefox/` — MV2 extension: connectNative lifecycle, managed-tab
  ownership, Disney+ adapter
- `agent/` — task escalation. `intents.py` is the shared utterance→intent
  grammar every host parses; each OS agent supplies its own executors:
  `agent.py` (Linux: recipes + VLM loop over marionette, confined to the
  managed Firefox window), `macos_agent.py` (macOS: `open`/apps/`devin`
  CLI + a desktop-wide VLM tier through the signed `streamremote-helper`
  broker — the only binary that ever needs OS privacy grants)
- `android/` — the phone app: pairing, buttons, press-to-record Listen,
  live task progress
- `deploy/` — `install.sh` OS dispatcher, `pairing.sh` token tool,
  `linux/` + `macos/` platform installers, env templates, launchers
- `tests/` — python unit tests (`python3 -m unittest discover tests`)

## Install

One entry point, on each host you want to control:

    deploy/install.sh            # detects OS; Linux asks which personality
    deploy/install.sh --bridge   # Linux: managed-Firefox media bridge
    deploy/install.sh --agent    # Linux: controller + task agent only
    deploy/install.sh            # macOS: desktop agent (one personality)

The installer templates repo paths into env files (mode 600, gitignored),
installs python deps into `.venv`, registers the service mechanism for the
platform (LaunchAgent on macOS, desktop-autostart for Linux bridge hosts),
then runs `deploy/pairing.sh` — which generates a phone token, stores only
its sha256, and prints the token + endpoint instructions once.

`deploy/pairing.sh --rotate` mints a new token (revokes the old phone).

**No tailscale required.** Two supported ways to reach a host:

- **LAN (default on fresh installs)** — `deploy/tls.sh` generates a
  self-signed cert; the controller serves HTTPS directly on
  `https://<lan-ip>:8787`. At pairing the app shows the cert's SHA-256
  and pins it (trust-on-first-use — the cert *is* the identity, so no
  CA or hostname check is involved). Re-pair if the host regenerates.
- **Tailscale** — `tailscale serve --bg --https=<PORT>
  http://127.0.0.1:8787`, endpoint `https://<machine>.<tailnet>:<PORT>`.
  If the controller's own TLS is also enabled, point tailscale at
  `https+insecure://127.0.0.1:8787` instead.

Any other HTTPS front (reverse proxy, self-managed cert) works too — the
app just needs an `https://` base URL per host, and holds a labeled list
of them so any number and mix of machines works.

Linux bridge hosts then need their managed-Firefox first-run steps
(profile sign-in, catalog entries) — printed by the installer.

`deploy/run-firefox.sh` repacks `dist/stream-remote-unsigned.xpi` from
`firefox/` sources and temp-installs it over marionette on every launch —
the extension always runs current code.

For the agent tier: `STREAM_REMOTE_OLLAMA` points at an Ollama serving a
pointer VLM (`ollama pull ahmadwaqar/holo-3.1:4b`). Same host or another
tailnet machine — the Mac used in development serves Ollama over
`tailscale serve` so the laptop never runs a model.

### macOS variant

`deploy/macos/install.sh` installs the controller as a LaunchAgent — no
browser pieces; actuation is `open`/`osascript`/the `devin` CLI
(`devin -r <id> -p` submits a prompt to a session matched from the
utterance), plus the VLM tier (needs one-time Screen Recording +
Accessibility grants to `screencapture`, `cliclick`, `osascript`). The
phone app pairs each host separately and the host spinner picks which
machine a command goes to.

## Security posture

- Controller binds loopback only; Tailscale Serve terminates HTTPS and
  asserts identity; every endpoint requires `Tailscale-User-Login` +
  bearer token (sha256 verifier — the raw token never lives on the host).
- Extension sees only catalog-resolved URLs; the phone never sends URLs,
  selectors, or code.
- One in-flight browser action; request ids are replay-safe; 10s
  freshness window; no queuing.
- The agent's hands are marionette actions scoped to the managed Firefox
  window; verification runs after every action.
- `deploy/controller.env`, the request ledger, `.venv/`, and `dist/` are
  gitignored. No secrets in the tree.
