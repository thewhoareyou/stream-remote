"""stream-remote controller — FastAPI on 127.0.0.1:8787.

Env:
  STREAM_REMOTE_SOCK      unix socket path for the native helper (0600)
  STREAM_REMOTE_SESSION   per-session random marker (required in helper hello)
  STREAM_REMOTE_TOKEN_HASH  sha256 of the paired phone bearer token
  STREAM_REMOTE_LEDGER    sqlite path (default ./requests.db)
  STREAM_REMOTE_CATALOG   catalog.json path (default ../contracts/catalog.json)
Auth: Authorization: Bearer <token> whose sha256 matches. When present
(injected by tailscale serve), Tailscale-User-Login is logged as the
identity; STREAM_REMOTE_REQUIRE_TS_LOGIN=1 makes it mandatory again.
"""
import asyncio
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from bridge import Bridge
from ledger import ACTION_VER, Ledger, negated

SOCK = os.environ.get(
    "STREAM_REMOTE_SOCK",
    os.path.join(tempfile.gettempdir(),
                 f"stream-remote-{os.getuid()}", "bridge.sock"))
MARKER = os.environ["STREAM_REMOTE_SESSION"]
TOKEN_HASH = os.environ["STREAM_REMOTE_TOKEN_HASH"]
# Ledger lives in per-user data dir by default — a packaged install
# (read-only /opt) can't keep state next to the code, and each login
# user gets their own pairings/history.
_DATA_DIR = os.path.join(
    os.environ.get("XDG_DATA_HOME",
                   os.path.expanduser("~/.local/share")), "stream-remote")
LEDGER_PATH = os.environ.get(
    "STREAM_REMOTE_LEDGER", os.path.join(_DATA_DIR, "requests.db"))
os.makedirs(os.path.dirname(os.path.abspath(LEDGER_PATH)), exist_ok=True)
CATALOG_PATH = os.environ.get(
    "STREAM_REMOTE_CATALOG",
    os.path.join(os.path.dirname(__file__), "..", "contracts", "catalog.json"))

EXPECTED_UID = os.getuid()
MAX_BODY = 2048
FRESH_WINDOW = 10.0   # admit only within 10s of sent_at
FUTURE_SKEW = 5.0

NAV_OPS = {"watch", "details"}
VALID_OPS = {"watch", "details", "pause", "resume", "seek",
             "volume_step", "next_episode", "skip_intro", "skip_ad"}

# "bridge" hosts drive a managed Firefox; "agent" installs have no media
# ops. Empty = bridge on Linux, macos on Mac (back-compat).
PERSONALITY = os.environ.get("STREAM_REMOTE_PERSONALITY", "")
# Optional hard check on the helper hello's DISPLAY (e.g. ":99") so a
# stray desktop Firefox can never claim the bridge socket.
EXPECTED_DISPLAY = os.environ.get("STREAM_REMOTE_EXPECTED_DISPLAY", "")
# Utterance transcripts aid phrase-table evolution; opting out stops
# every phrase store — utterance log, interaction rows, derived queries.
LOG_UTTERANCES = os.environ.get("STREAM_REMOTE_LOG_UTTERANCES", "1") != "0"
# Route memory recalls a past task's recipe for a content-identical
# utterance; opt out to force every task through the model router.
ROUTE_RECALL = os.environ.get("STREAM_REMOTE_ROUTE_RECALL", "1") != "0"
UTTERANCE_RETENTION_S = float(
    os.environ.get("STREAM_REMOTE_UTTERANCE_RETENTION_S", str(7 * 86400)))
INTERACTION_RETENTION_S = float(
    os.environ.get("STREAM_REMOTE_INTERACTION_RETENTION_S", str(7 * 86400)))

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
ledger = Ledger(LEDGER_PATH)
bridge = Bridge(marker=MARKER, expected_uid=EXPECTED_UID,
                expected_display=EXPECTED_DISPLAY)

with open(CATALOG_PATH) as _f:
    CATALOG = json.load(_f)["titles"]


def _now():
    return datetime.now(timezone.utc)


def _err(status_code, status, code, message):
    return JSONResponse(status_code=status_code, content={
        "status": status, "code": code, "message": message})


# tailscale serve injects Tailscale-User-Login; LAN/TLS mode has no proxy
# so the bearer token alone is the identity. Set REQUIRE_TS_LOGIN=1 to
# hard-require the header behind a tailnet front.
REQUIRE_TS_LOGIN = os.environ.get("STREAM_REMOTE_REQUIRE_TS_LOGIN", "0") == "1"


async def auth(req: Request):
    login = req.headers.get("tailscale-user-login", "")
    bearer = req.headers.get("authorization", "")
    token = bearer.removeprefix("Bearer ").strip()
    digest = hashlib.sha256(token.encode()).hexdigest() if token else ""
    identity = "lan"
    if digest and digest == TOKEN_HASH:
        pass  # the original shared token still works
    elif digest:
        # ...or a per-device credential issued through invite pairing.
        # Only a verifier lives on the host; revoking one phone leaves
        # the others connected.
        dev = ledger.device_for_token_hash(digest)
        if not dev:
            return None
        identity = dev["label"]
    else:
        return None
    if REQUIRE_TS_LOGIN and not login:
        return None
    return login or identity


def _loopback(req: Request) -> bool:
    """Invite lifecycle + device approval are desktop-side operations —
    the helper/script runs on this machine. The phone-facing half
    (/v1/pair/redeem) deliberately isn't gated: it presents the invite
    itself as proof.

    Behind `tailscale serve` EVERY request arrives from 127.0.0.1 — so
    a request carrying a Tailscale-User-Login identity (injected by the
    proxy) is proxied, not local, and never gets desktop trust. A local
    process can't gain anything by adding the header: it would only
    disqualify itself."""
    client = req.client.host if req.client else ""
    if client not in ("127.0.0.1", "::1", "localhost"):
        return False
    return not req.headers.get("tailscale-user-login")


def _authed_or_loopback(req: Request, login):
    """The setup UI (GTK app / menubar) runs on this machine with no
    token — same trust level as the pair-approval endpoints. Remote
    callers still need a credential."""
    return login or _loopback(req)


@app.middleware("http")
async def limits(req: Request, call_next):
    if req.method == "POST" and int(req.headers.get("content-length", 0)) > MAX_BODY:
        return _err(422, "rejected", "body_too_large", "Request too large.")
    ct = req.headers.get("content-type", "")
    if req.method == "POST" and "application/json" not in ct:
        return _err(422, "rejected", "non_json", "JSON only.")
    return await call_next(req)


@app.get("/v1/state")
async def state(req: Request, login=Depends(auth)):
    if not _authed_or_loopback(req, login):
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    media = _media_capable()
    return {
        "status": "ok",
        "session_ready": True,
        "browser_connected": bridge.connected,
        "generation": bridge.generation,
        "supported_ops": sorted(VALID_OPS) if media else [],
        "capabilities": {
            # installed personality (bridge vs agent vs macos) — what the
            # host CAN do, independent of whether a browser is live now
            "media_ops": media,
            "browser_connected": bridge.connected,
            "agent": "macos" if _macos_backend() else "linux",
            "task_armed": time.time() < _armed_until},
        "observed_at": _now().isoformat()}


# ---------- phone pairing (shared by both desktop hosts) ----------
# Flow: desktop creates a single-use invite (loopback only) and shows
# the URI/QR; the phone POSTs redeem with the invite; the desktop
# approves; the phone's next redeem poll receives a per-device
# credential — once. The permanent bearer token never leaves
# pairing.sh and never rides the URI.
PAIR_TTL_S = float(os.environ.get("STREAM_REMOTE_PAIR_TTL_S", "120"))


@app.post("/v1/pair/invite")
async def pair_invite(req: Request):
    """Desktop side: mint a single-use invite for a short window.
    Loopback only — a remote caller must not mint invitations."""
    if not _loopback(req):
        return _err(403, "rejected", "loopback_only",
                    "Invites are created on the computer.")
    try:
        body = await req.json()
    except Exception:
        body = {}
    invite = secrets.token_urlsafe(16)
    ledger.create_invite(invite, PAIR_TTL_S)
    # The URI the phone redeems — endpoint + cert identity + invite.
    # Raw values come from the caller (the desktop helper knows this
    # host's reachable URL + cert fingerprint; the controller only
    # sees its bind address).
    endpoint = str(body.get("endpoint", "")).rstrip("/")
    fp = re.sub(r"[^0-9A-Fa-f]", "", str(body.get("fingerprint", "")))
    label = str(body.get("label", ""))[:60] or os.uname().nodename
    uri = (f"sr://pair?v=1&e={urllib.parse.quote(endpoint, safe='')}"
           f"&i={invite}&f={fp}&l={urllib.parse.quote(label, safe='')}")
    return {"status": "ok", "invite": invite, "expires_in": PAIR_TTL_S,
            "uri": uri}


@app.post("/v1/pair/redeem")
async def pair_redeem(req: Request):
    """Phone side: present the invitation itself as proof. State
    machine lives in the ledger — every transition is atomic."""
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")
    invite = str(body.get("invite", ""))
    device = str(body.get("device", ""))[:80] or "phone"
    state, credential = ledger.redeem_invite(invite, device)
    if state == "approved" and credential:
        return {"status": "ok", "code": "approved", "token": credential,
                "message": "Pairing approved."}
    if state == "pending":
        return {"status": "ok", "code": "pending",
                "message": "Approve on the computer to finish pairing."}
    if state == "conflict":
        return _err(409, "rejected", "invite_in_use",
                    "That code is already being used by another device —"
                    " ask for a new one.")
    code = {"expired": "invite_expired", "cancelled": "invite_cancelled",
            "consumed": "invite_consumed"}.get(state, "unknown_invite")
    return _err(410, "rejected", code,
                "That pairing invitation is no longer valid — ask for a"
                " new code on the computer.")


@app.get("/v1/pair/pending")
async def pair_pending(req: Request):
    if not _loopback(req):
        return _err(403, "rejected", "loopback_only",
                    "Approvals happen on the computer.")
    return {"status": "ok", "pending": ledger.pending_invites()}


@app.post("/v1/pair/approve")
async def pair_approve(req: Request):
    """Desktop confirms a phone's redeem — mints its credential (only a
    verifier is stored) and stages it for the phone's next poll."""
    if not _loopback(req):
        return _err(403, "rejected", "loopback_only",
                    "Approvals happen on the computer.")
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")
    invite = str(body.get("invite", ""))
    label = str(body.get("label", ""))[:80] or "phone"
    token = secrets.token_urlsafe(32)
    ok = ledger.approve_invite(
        invite, uuid.uuid4().hex, label, token,
        hashlib.sha256(token.encode()).hexdigest())
    if not ok:
        return _err(410, "rejected", "not_pending",
                    "No pending invitation with that id.")
    return {"status": "ok", "message": f"Approved {label}."}


@app.post("/v1/pair/cancel")
async def pair_cancel(req: Request):
    if not _loopback(req):
        return _err(403, "rejected", "loopback_only",
                    "Cancels happen on the computer.")
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")
    ledger.cancel_invite(str(body.get("invite", "")))
    return {"status": "ok"}


@app.get("/v1/devices")
async def devices(req: Request, login=Depends(auth)):
    if not _authed_or_loopback(req, login):
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    return {"status": "ok",
            "devices": [d for d in ledger.devices_list()
                        if not d["revoked"]]}


@app.post("/v1/devices/revoke")
async def device_revoke(req: Request, login=Depends(auth)):
    if not _authed_or_loopback(req, login):
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")
    device_id = str(body.get("device_id", ""))
    if not ledger.revoke_device(device_id):
        return _err(404, "rejected", "unknown_device",
                    "No paired device with that id.")
    return {"status": "ok", "message": "Device revoked."}


# ---------- favorites — quick-launch phrases/tasks per host ----------

@app.get("/v1/favorites")
async def favorites(req: Request, login=Depends(auth)):
    if not _authed_or_loopback(req, login):
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    return {"status": "ok", "favorites": ledger.favorites_list()}


@app.post("/v1/favorites")
async def favorite_add(req: Request, login=Depends(auth)):
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")
    label = str(body.get("label", "")).strip()
    text = str(body.get("text", "")).strip()
    op = str(body.get("op", "")).strip()
    if not label or not (text or op):
        return _err(422, "rejected", "needs_content",
                    "A favorite needs a label plus a phrase or command.")
    fav_id = secrets.token_urlsafe(8)
    ledger.favorite_add(fav_id, label, text, op,
                        str(body.get("title", "")),
                        str(body.get("service", "")))
    return {"status": "ok", "fav_id": fav_id,
            "message": f"Saved '{label}'."}


@app.delete("/v1/favorites/{fav_id}")
async def favorite_remove(fav_id: str, req: Request,
                          login=Depends(auth)):
    if not _authed_or_loopback(req, login):
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    if not ledger.favorite_remove(fav_id):
        return _err(404, "rejected", "unknown_favorite",
                    "No favorite with that id.")
    return {"status": "ok"}


def _resolve_title(spoken: str):
    """Spoken title -> canonical catalog id. Matches the catalog key,
    display_name, or any entry in the title's 'aliases' list
    (case-insensitive, leading 'the/a/an' ignored on BOTH sides)."""
    def norm(s):
        return re.sub(r"^(the|a|an)\s+", "", str(s).strip().lower())
    t = norm(spoken)
    for tid, entry in CATALOG.items():
        names = {norm(tid), norm(entry.get("display_name", ""))}
        names |= {norm(a) for a in entry.get("aliases", [])}
        if t in names:
            return tid
    return None


def _validate(body):
    """Schema-lite validation (unknown fields, ranges, required args)."""
    if not isinstance(body, dict):
        return ("invalid", "not an object")
    allowed = {"id", "sent_at", "op", "title", "seconds", "points",
               "interaction"}
    extra = set(body) - allowed
    if extra:
        return ("invalid", f"unknown fields: {sorted(extra)}")
    ix = body.get("interaction")
    if ix is not None and not (isinstance(ix, str) and re.fullmatch(
            r"[0-9a-fA-F-]{36}", ix)):
        return ("invalid", "interaction must be a uuid")
    rid = body.get("id")
    if not isinstance(rid, str) or not re.fullmatch(
            r"[0-9a-fA-F-]{36}", rid or ""):
        return ("invalid", "id must be a uuid")
    op = body.get("op")
    if op not in VALID_OPS:
        return ("invalid", "unknown op")
    has_title = "title" in body
    has_seconds = "seconds" in body
    has_points = "points" in body
    if op in ("watch", "details"):
        if not has_title or _resolve_title(body["title"]) is None:
            return ("unknown_title",
                    f"'{body.get('title')}' is not in the host catalog "
                    "— trying the task agent. (say 'play <title> on "
                    "youtube' for the fast path, or add it to "
                    "contracts/catalog.json)")
        if has_seconds or has_points:
            return ("invalid", "unexpected argument")
    elif op == "seek":
        if body.get("seconds") not in (-30, -10, 10, 30):
            return ("invalid", "seconds must be one of -30,-10,10,30")
        if has_title or has_points:
            return ("invalid", "unexpected argument")
    elif op == "volume_step":
        if body.get("points") not in (-10, 10):
            return ("invalid", "points must be -10 or 10")
        if has_title or has_seconds:
            return ("invalid", "unexpected argument")
    else:  # no-arg ops
        if has_title or has_seconds or has_points:
            return ("invalid", "unexpected argument")
    sent = body.get("sent_at")
    if not isinstance(sent, str):
        return ("invalid", "sent_at missing")
    try:
        t = datetime.fromisoformat(sent.replace("Z", "+00:00")).timestamp()
    except Exception:
        return ("invalid", "sent_at unparsable")
    if not (-FUTURE_SKEW <= time.time() - t <= FRESH_WINDOW):
        return ("stale", "stale request")
    return None


_busy = asyncio.Lock()

# Timestamp of the last command/task — the off-hours reviewer's idle gate.
# Arm heartbeats and utterance logs don't count: they can fire while the
# app is simply left open.
_last_activity = 0.0

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)


def _redact(text: str) -> str:
    """Strip full URLs before a phrase hits local storage."""
    return _URL_RE.sub("[url]", text)


async def _launch_browser():
    # Ask the launch owner to start the managed Firefox. start-firefox.sh
    # dedupes and detaches; we only wait for the helper to register.
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "..", "deploy", "start-firefox.sh")
    try:
        await asyncio.create_subprocess_exec(
            script,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True)
        return True
    except Exception as e:
        print(f"[launch] failed: {e}", flush=True)
        return False


@app.post("/v1/commands")
async def commands(req: Request, login=Depends(auth)):
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")

    problem = _validate(body)
    if problem:
        return _err(422, "rejected", problem[0], problem[1])

    global _last_activity
    _last_activity = time.time()
    ledger.bump_activity("command")
    interaction = body.get("interaction")
    if isinstance(interaction, str):
        ledger.upsert_interaction(
            interaction, route=f"cmd:{body['op']}", op=body["op"],
            request_id=body["id"], attempt=True)

    # Ledger: replay/ID-conflict semantics
    res = ledger.reserve(body["id"], body)
    if res == "conflict":
        return _err(409, "rejected", "id_conflict",
                    "Request id already used with different content.")
    if res == "duplicate":
        stored = ledger.lookup(body["id"])
        return JSONResponse(status_code=200, content={
            "id": body["id"], "status": stored["status"],
            "code": stored["code"], "message": stored["message"],
            "observed": stored["observed"] or {}})

    if not bridge.connected:
        # Only navigation ops may launch the managed browser (spec section 4).
        if body["op"] in NAV_OPS:
            await _launch_browser()
            for _ in range(30):            # wait briefly for registration
                if bridge.connected:
                    break
                await asyncio.sleep(0.5)
        if not bridge.connected:
            ledger.finish(body["id"], "unavailable", "browser_unavailable",
                          "Firefox is not connected to the controller.", {})
            return _err(503, "unavailable", "browser_unavailable",
                        "Firefox is not connected to the controller.")

    if _busy.locked() or _task_busy.locked():
        ledger.finish(body["id"], "rejected", "busy",
                      "Another operation is in flight.", {})
        return _err(409, "rejected", "busy",
                    "Another operation is in flight.")

    # Resolve catalog title -> URL/identity on the XPS; the phone never
    # supplies URLs. Extension receives the resolved target only.
    payload = dict(body)
    if body["op"] in NAV_OPS:
        canonical = _resolve_title(body["title"])
        entry = CATALOG.get(canonical, {})
        url = entry.get("series_url", "")
        if not url or url.startswith("FILL_IN"):
            ledger.finish(body["id"], "unavailable", "catalog_unset",
                          f"No saved series page for {body['title']} yet.", {})
            return _err(503, "unavailable", "catalog_unset",
                        f"No saved series page for {body['title']} yet.")
        payload["title"] = canonical
        payload["title_url"] = url
        payload["expected_identity"] = entry.get("expected_identity", "")

    deadline = 25.0 if body["op"] in NAV_OPS else 4.0
    async with _busy:
        result = await bridge.command(body["id"], payload, deadline)
    status = result.get("status", "unknown")
    ledger.finish(body["id"], status, result.get("code"),
                  result.get("message"), result.get("observed"))
    if (result.get("observed") or {}).get("player") == "playing":
        # Playback observation — feeds quiet-hour selection so the
        # reviewer avoids the hours the TV is actually in use, not
        # just the hours nobody issued commands.
        ledger.bump_activity("playback")
    if isinstance(interaction, str):
        ledger.upsert_interaction(
            interaction, status=status, code=result.get("code"),
            message=result.get("message"))
    return JSONResponse(status_code=200, content={
        "id": body["id"], "status": status, "code": result.get("code"),
        "message": result.get("message"), "observed": result.get("observed") or {}})


@app.post("/v1/utterances")
async def utterances(req: Request, login=Depends(auth)):
    """Record a recognized voice phrase (matched or missed) so the phrase
    table can evolve toward what users actually say."""
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")
    text = body.get("text")
    matched = body.get("matched")
    if not isinstance(text, str) or not text.strip() or len(text) > 300:
        return _err(422, "rejected", "invalid", "text must be <=300 chars.")
    if not isinstance(matched, bool):
        return _err(422, "rejected", "invalid", "matched must be a bool.")
    op = body.get("op")
    if LOG_UTTERANCES:
        ledger.log_utterance(login, text.strip(), matched,
                             op if isinstance(op, str) else None)
    # Interaction ledger: one row per phone-initiated interaction —
    # the command/task result upserts onto this same row.
    ix = body.get("interaction")
    if isinstance(ix, str) and re.fullmatch(r"[0-9a-fA-F-]{36}", ix):
        ignored = body.get("ignored") is True
        ledger.upsert_interaction(
            ix,
            phrase=_redact(text.strip()) if LOG_UTTERANCES else None,
            route="ignored" if ignored else None,
            op=op if isinstance(op, str) else None,
            status="ignored" if ignored else "logged")
        ledger.bump_activity("utterance")
    return {"status": "ok"}


@app.post("/v1/feedback")
async def feedback(req: Request, login=Depends(auth)):
    """One-tap 'That didn't work' — a user correction always outweighs a
    model's own success claim when the reviewer reads the evidence."""
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")
    ix = body.get("interaction")
    if not isinstance(ix, str) or not re.fullmatch(
            r"[0-9a-fA-F-]{36}", ix):
        return _err(422, "rejected", "invalid",
                    "interaction must be a uuid.")
    if ledger.set_feedback(ix, "wrong"):
        return {"status": "ok"}
    return _err(404, "rejected", "not_found", "Unknown interaction id.")


@app.get("/v1/utterances")
async def list_utterances(login=Depends(auth)):
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    return {"status": "ok", "utterances": ledger.recent_utterances()}


_task_busy = asyncio.Lock()

# Arm window: /v1/task only runs while the phone has recently proven
# it's in front of someone — the app POSTs /v1/arm on resume and
# heartbeats while foregrounded. In-memory only: restart = disarmed.
ARM_WINDOW_S = 120
_armed_until = 0.0


_warm_lock = threading.Lock()


def _warm_model() -> None:
    """Best-effort Ollama preload fired on arm: a task can follow within
    seconds, so start the pointer model's load now instead of inside the
    first VLM step. No-op when no Ollama is reachable."""
    import http.client as _hc
    if not _warm_lock.acquire(blocking=False):
        return
    try:
        _warm_model_inner(_hc)
    finally:
        _warm_lock.release()


def _warm_model_inner(_hc) -> None:
    m = re.match(r"(https?)://([^/:]+)(?::(\d+))?",
                 os.environ.get("STREAM_REMOTE_OLLAMA",
                                "http://127.0.0.1:11434"))
    model = os.environ.get("STREAM_REMOTE_MODEL",
                           "ahmadwaqar/holo-3.1:4b")
    try:
        conn = (_hc.HTTPSConnection if m.group(1) == "https"
                else _hc.HTTPConnection)(
            m.group(2), int(m.group(3) or 443), timeout=240)
        body = json.dumps({"model": model, "prompt": "",
                           "stream": False}).encode()
        conn.putrequest("POST", "/api/generate", skip_host=True)
        conn.putheader("Host", "localhost:11434")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        conn.getresponse().read()
        conn.close()
    except Exception:
        pass


@app.post("/v1/arm")
async def arm(req: Request, login=Depends(auth)):
    global _armed_until
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    _armed_until = time.time() + ARM_WINDOW_S
    # Only an arm tied to an imminent capture warms the model — the 45s
    # heartbeat keeps the host armed without holding its VRAM hostage
    # during button-only sessions.
    if req.query_params.get("warm"):
        asyncio.get_running_loop().create_task(
            asyncio.to_thread(_warm_model))
    return {"status": "ok", "armed_until": _armed_until}


@app.post("/v1/task")
async def task(req: Request, login=Depends(auth)):
    """Freeform task: utterances that miss the phrase table get run by
    the local agent loop (marionette + pointer model on the Mac)."""
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    try:
        body = await req.json()
    except Exception:
        return _err(422, "rejected", "bad_json", "Body must be JSON.")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 300:
        return _err(422, "rejected", "invalid", "text must be <=300 chars.")
    ix = body.get("interaction")
    interaction = ix if isinstance(ix, str) and re.fullmatch(
        r"[0-9a-fA-F-]{36}", ix) else None
    # A negated utterance is a correction, not a request — the phone
    # drops leading negations itself, but paraphrases like "could you
    # not play X" pass its guard and must die here, before recall or
    # the VLM can turn them into an action.
    if negated(text):
        if interaction:
            ledger.upsert_interaction(
                interaction,
                phrase=_redact(text.strip()) if LOG_UTTERANCES else None,
                route="ignored", status="ignored", attempt=True)
        return {"status": "ok", "code": "ignored",
                "message": "Understood — not acting."}
    if time.time() > _armed_until:
        return _err(423, "rejected", "disarmed",
                    "Agent disarmed — open the app (armed for "
                    f"{ARM_WINDOW_S}s).")
    if _task_busy.locked() or _busy.locked():
        return _err(409, "rejected", "busy",
                    "Another operation is in flight.")

    # The managed-browser requirement exists only on bridge hosts —
    # the extension must be up before the agent can drive. Agent and
    # macOS installs use a manually configured browser (see
    # deploy/linux/install.sh); launching the managed build would be
    # wrong there, and the worker's connect retry covers startup.
    if _media_capable():
        if not bridge.connected:
            await _launch_browser()
            for _ in range(30):
                if bridge.connected:
                    break
                await asyncio.sleep(0.5)
        if not bridge.connected:
            return _err(503, "unavailable", "browser_unavailable",
                        "Firefox is not connected to the controller.")

    global _last_activity
    _last_activity = time.time()
    ledger.bump_activity("task")
    if interaction:
        ledger.upsert_interaction(
            interaction,
            phrase=_redact(text.strip()) if LOG_UTTERANCES else None,
            route="task", attempt=True)

    script = os.environ.get(
        "STREAM_REMOTE_AGENT",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "agent", "agent.py"))
    env = dict(os.environ)
    if interaction:
        env["STREAM_REMOTE_INTERACTION"] = interaction
    # Route memory: a content-identical past utterance's proven recipe
    # is passed to the agent as a hint — a free deterministic hit
    # before the model router spends a call on it.
    hint = ledger.match_route(_redact(text.strip())) if ROUTE_RECALL else None
    if hint:
        env["STREAM_REMOTE_ROUTE_HINT"] = json.dumps(hint)
    # Both locks held for the whole run: the agent and a deterministic
    # command would otherwise drive the same managed browser at once.
    async with _task_busy, _busy:
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, script, text.strip(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=env)
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), 130)
                result = json.loads(out.decode().strip().splitlines()[-1])
            except asyncio.TimeoutError:
                # A timed-out worker must not keep driving the browser —
                # kill and reap before the locks release.
                proc.kill()
                await proc.wait()
                result = {"status": "unknown", "code": "timeout",
                          "message": "Agent timed out and was stopped."}
            except asyncio.CancelledError:
                # Same guarantee on handler cancellation (disconnect,
                # shutdown): the child dies before the locks do.
                proc.kill()
                try:
                    await asyncio.shield(proc.wait())
                except asyncio.CancelledError:
                    pass
                raise
        except Exception as e:
            result = {"status": "unknown", "code": "agent_error",
                      "message": str(e)}
    if interaction:
        # Record HOW the task resolved — grammar/recall/router/vlm — so
        # the route can be recalled for future paraphrases, and a 'wrong'
        # verdict propagates back to the source recipe.
        route, op, service = "task", None, None
        resolved = result.get("resolved")
        if isinstance(resolved, dict) and result.get("status") == "ok":
            intent = resolved.get("intent") or {}
            kind = intent.get("kind")
            if kind:
                route = f"task:{resolved.get('via', 'vlm')}:{kind}"
                op = intent.get("q") or intent.get("thing")
                # Canonical service travels WITH the op — recall must
                # never re-derive it from the phrase (a service-looking
                # word inside the title once won: 'Netflix vs the
                # World on Hulu' recalled as netflix).
                service = intent.get("service")
                if kind == "youtube_play":
                    ledger.bump_activity("playback")
        ledger.upsert_interaction(
            interaction, status=result.get("status", "unknown"),
            code=result.get("code"),
            # task messages and ops are free-form model text — they
            # can echo the transcript, so opted-out hosts store neither
            message=result.get("message") if LOG_UTTERANCES else None,
            route=route,
            op=op if LOG_UTTERANCES else None,
            service=service,
            ver=ACTION_VER,
            source=result.get("recalled"))
    return JSONResponse(status_code=200, content={
        "status": result.get("status", "unknown"),
        "code": result.get("code", ""),
        "message": result.get("message", ""),
        "timing_ms": result.get("timing_ms")})


PERMS_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", "agent", "macos_perms.py")


def _macos_backend():
    agent = os.environ.get("STREAM_REMOTE_AGENT", "")
    return agent.endswith("macos_agent.py") and os.path.exists(PERMS_SCRIPT)


@app.get("/v1/permissions")
async def permissions(login=Depends(auth)):
    """Functional privacy-grant probes (macOS backend only)."""
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    if not _macos_backend():
        return _err(501, "rejected", "unsupported",
                    "No permission probe on this host.")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, PERMS_SCRIPT, "--check",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate(), 30)
    return JSONResponse(json.loads(out.decode()))


@app.post("/v1/permissions/request")
async def permissions_request(login=Depends(auth)):
    """Asks the helper to pop the native macOS grant dialogs for
    whichever grant it's still missing."""
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    if not _macos_backend():
        return _err(501, "rejected", "unsupported",
                    "No permission probe on this host.")
    proc = await asyncio.create_subprocess_exec(
        "python3", PERMS_SCRIPT, "--request",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate(), 30)
    return JSONResponse(json.loads(out.decode()))


@app.post("/v1/helper/install")
async def helper_install(login=Depends(auth)):
    """Builds + bootstraps streamremote-helper (swift compile, ad-hoc
    sign, LaunchAgent). First-time setup only."""
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    if not _macos_backend():
        return _err(501, "rejected", "unsupported",
                    "No helper on this host.")
    proc = await asyncio.create_subprocess_exec(
        "python3", PERMS_SCRIPT, "--install",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate(), 310)
    return JSONResponse(json.loads(out.decode()))


@app.get("/v1/task/progress")
async def task_progress(login=Depends(auth)):
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    p = os.path.join(
        os.environ.get("XDG_RUNTIME_DIR")
        or os.path.join(tempfile.gettempdir(),
                        f"stream-remote-{os.getuid()}"),
        "stream-remote", "agent-progress")
    try:
        with open(p) as f:
            return json.loads(f.read())
    except OSError:
        return {"line": "", "ts": 0}


@app.get("/v1/commands/{request_id}")
async def command_status(request_id: str, login=Depends(auth)):
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    stored = ledger.lookup(request_id)
    if not stored:
        return _err(404, "rejected", "not_found", "Unknown request id.")
    code = 202 if stored["status"] == "pending" else 200
    return JSONResponse(status_code=code, content={
        "id": request_id, "status": stored["status"],
        "code": stored["code"], "message": stored["message"],
        "observed": stored["observed"] or {}})


def _media_capable() -> bool:
    """Deterministic media ops exist only on bridge-personality hosts."""
    if _macos_backend():
        return False
    return PERSONALITY != "agent"


@app.get("/v1/review")
async def review_latest(login=Depends(auth)):
    """Latest off-hours review report (markdown)."""
    if not login:
        return _err(401, "rejected", "unauthorized", "No valid identity.")
    try:
        with open(os.path.join(REVIEW_DIR, "latest.md")) as f:
            return {"status": "ok", "report": f.read()}
    except OSError:
        return {"status": "ok", "report": ""}


REVIEW_DIR = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR")
    or os.path.join(tempfile.gettempdir(), f"stream-remote-{os.getuid()}"),
    "stream-remote", "review")

# Utterance logging was opted out — delete what accumulated while it
# was on: stored phrases, task ops/messages, the raw utterance log,
# and every retained report that could quote them. Agent transcripts
# live on tmpfs and vanish at reboot.
if not LOG_UTTERANCES:
    ledger.purge_phrases()
    import glob
    for p in glob.glob(os.path.join(REVIEW_DIR, "*.md")):
        try:
            os.remove(p)
        except OSError:
            pass


async def _player_state_probe():
    """True if a managed player reports 'playing', False if no player is
    open, None when the signal can't be obtained (reviewer defers).
    On non-media hosts there IS no managed player — vacuously False."""
    if not _media_capable():
        return False
    try:
        r = await bridge.command(
            f"observe-{int(time.time())}", {"op": "observe"}, 2.0)
        if r.get("code") == "no_managed_tab":
            return False
        player = (r.get("observed") or {}).get("player")
        return None if player is None else player == "playing"
    except Exception:
        return None


async def _review_loop():
    """Off-hours reviewer: inside the configured window, on the
    least-used hour, once per night, only when the box is fully idle.
    Never takes _busy/_task_busy — the probe is a read-only observe."""
    from review import (REVIEW_ENABLED, REVIEW_IDLE_S, REVIEW_LOOKBACK_S,
                        build_prompt, call_review_model, gates_ok,
                        group_interactions, phrase_clusters,
                        quiet_slot_hour, render_report)
    if not REVIEW_ENABLED:
        return
    ran_night = None
    while True:
        await asyncio.sleep(300)
        try:
            if (int(time.strftime("%H"))
                    != quiet_slot_hour(ledger.activity_buckets())):
                continue
            night = time.strftime("%Y-%m-%d")
            if ran_night == night:
                continue
            probe = await _player_state_probe()
            ok, _ = gates_ok(
                last_activity=_last_activity,
                task_busy=_task_busy.locked(), cmd_busy=_busy.locked(),
                player_playing=probe)
            if not ok:
                continue
            rows = ledger.interactions_since(REVIEW_LOOKBACK_S)
            # Semantic clustering merges paraphrase families into one
            # episode; an unavailable embed model falls back to literal
            # phrase grouping. The embed call is a blocking HTTP fetch —
            # keep it off the event loop so commands aren't queued
            # behind a cold model load.
            episodes = group_interactions(
                rows, await asyncio.to_thread(phrase_clusters, rows))
            if not episodes:
                ran_night = night  # empty nights count as attempted
                continue
            # Activity resuming between the gate and the write discards
            # the run — checked at each phase boundary so a mid-run
            # command never races a stale report onto disk.
            if time.time() - _last_activity < REVIEW_IDLE_S:
                continue
            out = await asyncio.to_thread(
                call_review_model, build_prompt(episodes))
            if time.time() - _last_activity < REVIEW_IDLE_S:
                continue
            os.makedirs(REVIEW_DIR, exist_ok=True)
            report = render_report(episodes, out)
            for name in (f"review-{night}.md", "latest.md"):
                with open(os.path.join(REVIEW_DIR, name), "w") as f:
                    f.write(report)
            ran_night = night  # burn the slot only on a written report
            print(f"[review] report written "
                  f"({len(episodes)} episodes)", flush=True)
        except Exception as e:
            print(f"[review] skipped: {e}", flush=True)


async def _prune_loop():
    while True:
        await asyncio.sleep(3600)
        try:
            ledger.prune(86400, UTTERANCE_RETENTION_S,
                         INTERACTION_RETENTION_S)
        except Exception:
            pass


@app.on_event("startup")
async def _startup():
    os.makedirs(os.path.dirname(SOCK), exist_ok=True)
    os.chmod(os.path.dirname(SOCK), 0o700)
    ledger.prune(86400, UTTERANCE_RETENTION_S, INTERACTION_RETENTION_S)
    asyncio.create_task(serve_task())
    asyncio.create_task(_prune_loop())
    asyncio.create_task(_review_loop())


async def serve_task():
    from bridge import serve
    await serve(SOCK, bridge)
