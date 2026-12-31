#!/usr/bin/env python3
"""stream-remote macOS agent — freeform task executor.

Same role as agent.py on the XPS (shared grammar -> route recall ->
model router -> deterministic recipes, VLM last) but actuation is
macOS-native: `open` for apps/URLs, the helper for desktop clicks,
and the `devin` CLI for driving Devin sessions.

Flagship shape: "open devin, find the conversation related to X, and
put in this prompt: Y" -> open Devin Desktop, match X against the
local session index, submit Y via `devin -r <id> -p` (detached — the
session runs and is watchable in Desktop).

Env:
  DEVIN_CLI   devin binary path (default "devin" on PATH)
"""

import base64
import difflib
import http.client
import json
import os
import re
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import intents
import macos_helper

DEVIN = os.environ.get("DEVIN_CLI", "devin")
SESSIONS_DB = os.path.expanduser("~/.local/share/devin/cli/sessions.db")
APP_DIRS = ("/Applications", os.path.expanduser("~/Applications"),
            "/System/Applications", "/System/Applications/Utilities")

OLLAMA = os.environ.get("STREAM_REMOTE_OLLAMA", "http://127.0.0.1:11434")
MODEL = os.environ.get("STREAM_REMOTE_MODEL", "ahmadwaqar/holo-3.1:4b")
MAX_STEPS = 10
STEP_TIMEOUT = 120

PROGRESS = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR")
        or os.path.join(tempfile.gettempdir(), f"stream-remote-{os.getuid()}"),
    "stream-remote", "agent-progress")

# Phone-generated interaction id — ties this task run back to the
# controller's interaction ledger (feedback + route memory).
_INTERACTION = os.environ.get("STREAM_REMOTE_INTERACTION", "")


def _progress(line):
    try:
        os.makedirs(os.path.dirname(PROGRESS), exist_ok=True)
        with open(PROGRESS, "w") as f:
            json.dump({"line": line, "ts": time.time()}, f)
    except OSError:
        pass


def _result(code, message, status="ok"):
    r = {"status": status, "code": code, "message": message}
    if _INTERACTION:
        r["interaction"] = _INTERACTION
    return r


def _unsupported(text):
    return _result("unsupported",
                   f"No recipe for: {text!r}.", status="fail")


# ---- devin session index ----------------------------------------------

STOP = {"the", "a", "an", "to", "for", "on", "of", "in", "and", "my",
        "conversation", "session", "thread", "chat", "about", "related",
        "that", "this", "one", "it"}


def _tokens(s):
    return [w for w in re.findall(r"[a-z0-9]+", s.lower())
            if w not in STOP and len(w) > 1]


def find_session(query):
    """Rank sessions by token overlap with title + working dir."""
    con = sqlite3.connect(f"file:{SESSIONS_DB}?mode=ro", uri=True)
    rows = con.execute(
        "SELECT id, title, working_directory, last_activity_at"
        " FROM sessions WHERE hidden = 0"
        " ORDER BY last_activity_at DESC").fetchall()
    con.close()
    q = _tokens(query)
    if not q:
        return None, rows
    scored = []
    for sid, title, cwd, act in rows:
        hay = set(re.findall(
            r"[a-z0-9]+",
            f"{title or ''} {os.path.basename(cwd)}".lower()))
        hits = sum(1 for t in q if t in hay)
        if hits:
            scored.append((hits, act, sid, title, cwd))
    if not scored:
        # fuzzy rescue: closest title by similarity
        best = None
        for sid, title, cwd, act in rows:
            r = difflib.SequenceMatcher(
                None, query.lower(), (title or "").lower()).ratio()
            if not best or r > best[0]:
                best = (r, act, sid, title, cwd)
        if best and best[0] >= 0.5:
            return best[2:], rows
        return None, rows
    scored.sort(key=lambda s: (-s[0], -s[1]))
    return scored[0][2:], rows


def devin_submit(session_id, cwd, prompt, wait=False):
    """Resume a session and submit a prompt. Detached by default so
    the turn runs while Desktop shows it."""
    args = [DEVIN, "-r", session_id, "-p", prompt,
            "--respect-workspace-trust", "false"]
    kw = {"cwd": cwd if cwd and os.path.isdir(cwd) else None}
    if wait:
        out = subprocess.run(args, capture_output=True, text=True,
                             timeout=600, **kw)
        return out.stdout.strip().splitlines()[-1] if out.stdout else ""
    subprocess.Popen(args, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL,
                     start_new_session=True, **kw)
    return None


# ---- recipes ------------------------------------------------------------

DOMAIN = re.compile(
    r"^(?:[\w-]+\.)+(?:com|net|org|io|ai|dev|tv|app|co|me|edu|gov)(/\S*)?$")


def open_thing(name, prefer_url=False):
    name = name.strip().rstrip(".")
    if not name:
        return _result("invalid", "Open what?")
    if DOMAIN.match(name) or (prefer_url and "." in name
                              and " " not in name):
        url = name if "://" in name else f"https://{name}"
        _progress(f"opening {url}")
        subprocess.run(["open", url], timeout=15)
        return _result("opened", f"Opened {name}.")
    apps = []
    for d in APP_DIRS:
        try:
            apps += [(a, d) for a in os.listdir(d) if a.endswith(".app")]
        except OSError:
            pass
    n = name.lower().removesuffix(" app")
    match = next((a for a, _ in apps if a[:-4].lower() == n), None)
    if not match:
        match = next((a for a, _ in apps if n in a[:-4].lower()), None)
    if match:
        _progress(f"opening {match[:-4]}")
        subprocess.run(["open", "-a", match], timeout=15)
        return _result("opened", f"Opened {match[:-4]}.")
    path = os.path.expanduser(name)
    if os.path.exists(path):
        subprocess.run(["open", path], timeout=15)
        return _result("opened", f"Opened {name}.")
    # single word that isn't an app/path: try it as a site name
    if re.fullmatch(r"[a-z0-9+-]+", n):
        url = f"https://{KNOWN_SITES.get(n, n + '.com')}"
        _progress(f"opening {url}")
        subprocess.run(["open", url], timeout=15)
        return _result("opened", f"Opened {url}.")
    return _result("not_found",
                   f"No app, URL, or path matching {name!r}.",
                   status="fail")


KNOWN_SITES = {
    "youtube": "youtube.com", "netflix": "netflix.com",
    "twitch": "twitch.tv", "disney+": "disneyplus.com",
    "disneyplus": "disneyplus.com", "github": "github.com",
    "gmail": "gmail.com", "reddit": "reddit.com",
    "hulu": "hulu.com", "spotify": "open.spotify.com",
    "twitter": "x.com", "x": "x.com",
}


def devin_task(text):
    """Devin-targeted phrases. Splits the utterance into segments and
    picks out: open-devin, session lookup, prompt to submit."""
    _progress("parsing devin request")
    # split on commas and leading conjunctions
    segs = [s.strip() for s in re.split(r",|;|\band then\b", text)
            if s.strip()]
    segs = [re.sub(r"^(?:and|then)\s+", "", s, flags=re.I) for s in segs]

    want_open = False
    query = None
    prompt = None
    new_session = False

    for s in segs:
        m = re.match(r"(?:put in|type in|enter|send|give it|submit|run|"
                     r"add)\s+(?:this\s+)?(?:prompt|message|text)?"
                     r"\s*[:;-]?\s*(.+)$", s, re.I)
        if m:
            prompt = m.group(1).strip().rstrip(".")
            continue
        m = re.match(r"(?:find|open|search|look up|go to)\s+(?:the\s+)?"
                     r"(?:conversation|session|thread|chat)\s*"
                     r"(?:related to|about|for|on|called|named)?\s*(.+)$",
                     s, re.I)
        if m:
            query = m.group(1).strip().rstrip(".")
            continue
        m = re.match(r"(?:find|open|search|look up|go to)\s+(?:the\s+)?"
                     r"(.+?)\s+(?:conversation|session|thread|chat)\s*$",
                     s, re.I)
        if m:
            query = m.group(1).strip().rstrip(".")
            continue
        m = re.match(r"(?:the\s+)?(?:conversation|session|thread|chat)"
                     r"\s*(?:related to|about|for|on|called|named)"
                     r"\s+(.+)$", s, re.I)
        if m:
            query = m.group(1).strip().rstrip(".")
            continue
        m = re.match(r"(?:new|start)\s+(?:a\s+)?devin\s+"
                     r"(?:session|task|chat)\s*(?:to|for|that)?\s*(.*)$",
                     s, re.I)
        if m:
            new_session = True
            if m.group(1).strip():
                prompt = m.group(1).strip().rstrip(".")
            continue
        if re.search(r"\bdevin\b", s, re.I):
            want_open = True
            # "open devin, prompt: X" — trailing text after devin?
            m = re.search(r"devin\s+to\s+(.+)$", s, re.I)
            if m and not prompt:
                prompt = m.group(1).strip().rstrip(".")

    if want_open or prompt or query or new_session:
        _progress("opening Devin Desktop")
        subprocess.run(["open", "-a", "Devin"], timeout=15)
        time.sleep(1)

    if new_session:
        if not prompt:
            return _result("invalid", "New Devin session to do what?")
        _progress("starting new devin session")
        subprocess.Popen(
            [DEVIN, "-p", prompt, "--respect-workspace-trust", "false"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        return _result("submitted", "Started a new Devin session.")

    if query:
        _progress(f"searching sessions for {query!r}")
        hit, _rows = find_session(query)
        if not hit:
            return _result("not_found",
                           f"No session matches {query!r}.",
                           status="fail")
        sid, title, cwd = hit
        _progress(f"found session: {title}")
        if prompt:
            _progress(f"sending prompt to {title}")
            devin_submit(sid, cwd, prompt)
            return _result(
                "submitted",
                f"Sent your prompt to \"{title}\" — it's running now.")
        return _result(
            "opened",
            f"Found \"{title}\" — Devin Desktop is open; it's in your"
            " recent sessions.")

    if prompt:
        # no session named: continue most recent
        _progress("finding most recent session")
        con = sqlite3.connect(f"file:{SESSIONS_DB}?mode=ro", uri=True)
        row = con.execute(
            "SELECT id, title, working_directory FROM sessions"
            " WHERE hidden = 0"
            " ORDER BY last_activity_at DESC LIMIT 1").fetchone()
        con.close()
        if not row:
            return _result("not_found", "No Devin sessions exist.",
                           status="fail")
        sid, title, cwd = row
        _progress(f"sending prompt to {title}")
        devin_submit(sid, cwd, prompt)
        return _result("submitted",
                       f"Sent your prompt to \"{title}\".")

    if want_open:
        return _result("opened", "Devin Desktop is open.")
    return _unsupported(text)


# ---------- VLM tier: eyes + hands on the macOS desktop ----------
#
# Everything goes through streamremote-helper — the one binary that
# holds Screen Recording + Accessibility (see agent/macos_helper.swift).
# Without its grants, capture returns no_screen_recording and clicks
# land nowhere — surfaced honestly, never silently.

VLM_SYS = """You control a macOS desktop via actions.
Reply with ONE JSON object only. Actions:
{"action":"click","x":0-1000,"y":0-1000,"why":"what you are clicking, in 3-6 words"}
{"action":"type","text":"...","why":"what field and content"}
{"action":"key","key":"enter|escape|tab|backspace","why":"purpose"}
{"action":"scroll","dy":-500..500,"why":"what you are looking for"}
{"action":"done","message":"short result sentence"}
{"action":"fail","message":"why it cannot be done"}
Rules: act once per reply; click the center of the target; ALWAYS
include "why" naming the intended target (e.g. "first video
thumbnail", "search box"); when the goal is visibly achieved,
reply done."""

VERIFY_SYS = ("Look at the screenshot. Reply ONLY with "
              "{\"done\":true,\"message\":\"what was achieved, "
              "in <=8 words\"} if the goal is visibly achieved — "
              "for playback goals that means a video actually "
              "playing, not just a page open or a paused frame — "
              "otherwise {\"done\":false}.")

TRANSCRIPT = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR")
    or os.path.join(tempfile.gettempdir(), f"stream-remote-{os.getuid()}"),
    "agent-transcript.jsonl")


def _step_log(rec):
    if _INTERACTION:
        rec["interaction"] = _INTERACTION
    try:
        os.makedirs(os.path.dirname(TRANSCRIPT), exist_ok=True)
        with open(TRANSCRIPT, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def _png_size(b64):
    """PNG IHDR width/height — the helper captures at 1:1 points, so
    these are also the click coordinate space."""
    import struct
    raw = base64.b64decode(b64)
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        return {"w": 1440, "h": 900}
    w, h = struct.unpack(">II", raw[16:24])
    return {"w": w, "h": h}


_SHOT_SIZE = {"w": 1440, "h": 900}


def shot_b64():
    """Screenshot as base64 via the helper broker, downscaled for the
    pointer model when Pillow is available. _SHOT_SIZE always records
    the real display size — clicks stay in that coordinate space even
    though the model sees a smaller JPEG."""
    global _SHOT_SIZE
    if not macos_helper.ensure():
        raise RuntimeError("helper not running — "
                           "deploy/macos/install-helper.sh")
    r = macos_helper.rpc({"op": "capture"})
    if not r.get("ok"):
        raise RuntimeError(
            "capture failed — Screen Recording grant missing for "
            "streamremote-helper" if r.get("err") ==
            "no_screen_recording" else f"helper: {r.get('err')}")
    _SHOT_SIZE = _png_size(r["png"])
    # The pointer model only needs to point — a narrower frame means
    # proportionally fewer vision tokens and faster prompt eval.
    # Normalized 0-1000 coords still map to the real display.
    try:
        import io as _io
        from PIL import Image
        im = Image.open(_io.BytesIO(base64.b64decode(r["png"])))
        if im.width > 640:
            im = im.resize((640, round(im.height * 640 / im.width)),
                           Image.LANCZOS)
        buf = _io.BytesIO()
        im.convert("RGB").save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return r["png"]


def _helper(req):
    r = macos_helper.rpc(req)
    if not r.get("ok"):
        raise RuntimeError(f"helper {req['op']}: {r.get('err')}")


def click_norm(nx, ny, size):
    x = int(max(0, min(1000, int(nx))) / 1000 * size["w"])
    y = int(max(0, min(1000, int(ny))) / 1000 * size["h"])
    _helper({"op": "click", "x": x, "y": y})


def type_text(text):
    _helper({"op": "type", "text": text})


def key_press(name):
    kmap = {"enter": "return", "escape": "esc", "tab": "tab",
            "backspace": "delete"}
    _helper({"op": "key", "name": kmap.get(name.lower(), "return")})


def scroll(dy):
    _helper({"op": "scroll", "dy": int(dy)})


def ollama_chat(messages, model=MODEL):
    m = re.match(r"(https?)://([^/:]+)(?::(\d+))?", OLLAMA)
    scheme, host, port = m.group(1), m.group(2), int(m.group(3) or 443)
    conn = (http.client.HTTPSConnection if scheme == "https"
            else http.client.HTTPConnection)(
        host, port, timeout=90,
        **({"context": ssl.create_default_context()}
           if scheme == "https" else {}))
    body = json.dumps({
        "model": model, "stream": False, "format": "json",
        "options": {"temperature": 0, "num_ctx": 4096},
        "messages": messages}).encode()
    conn.putrequest("POST", "/api/chat", skip_host=True)
    conn.putheader("Host", "localhost:11434")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", str(len(body)))
    conn.endheaders(body)
    r = conn.getresponse()
    data = json.loads(r.read())
    conn.close()
    if r.status != 200:
        raise RuntimeError(f"ollama {r.status}: {data}")
    return data["message"]["content"]


def classify_intent(text):
    """Small-model fuzzy route: on a grammar miss, the local model maps
    the utterance into the FIXED intent enum only — it can never invent
    an action. Anything odd falls through to the VLM tier unchanged.
    Shared grammar lives in intents.py — this file only owns the call."""
    try:
        out = ollama_chat([
            {"role": "system", "content": intents.CLASSIFY_SYS},
            {"role": "user", "content": text}])
    except Exception:
        return None
    return intents.parse_classify_reply(out)


def _parse_action(raw):
    return json.loads(raw.strip().removeprefix("```json")
                      .removesuffix("```").strip())


def vlm_task(goal):
    _progress(f"asking the agent: {goal[:60]}")
    start = time.time()
    task_id = int(start)
    history = []

    def _finish(result):
        _step_log({"task": task_id, "goal": goal, "done": True,
                   "result": result, "elapsed": time.time() - start})
        return result
    pending_shot = None  # (b64, ts) — verify shot reused as next step's
    for step in range(MAX_STEPS):
        if time.time() - start > STEP_TIMEOUT:
            return _finish({"status": "unknown", "code": "timeout",
                            "message": "Ran out of time mid-task."})
        try:
            if pending_shot and time.time() - pending_shot[1] < 2.0:
                shot = pending_shot[0]
            else:
                shot = shot_b64()
            size = _SHOT_SIZE
            pending_shot = None
        except Exception as e:
            return _finish({"status": "unknown", "code": "shot_failed",
                            "message": f"Screenshot failed: {e}"})
        msg = [{"role": "system", "content": VLM_SYS},
               {"role": "user",
                "content": (f"Goal: {goal}\n"
                            f"Actions so far: {json.dumps(history) or '[]'}"
                            "\nReply with ONE JSON action."),
                "images": [shot]}]
        try:
            raw = ollama_chat(msg)
        except Exception as e:
            return _finish({"status": "unknown", "code": "model_failed",
                            "message": f"Pointer model failed: {e}"})
        try:
            act = _parse_action(raw)
        except Exception:
            act = {"action": "fail",
                   "message": f"unparsable reply: {raw[:120]}"}
        action = act.get("action")
        history.append(action)
        detail = act.get("why") or act.get("message") or json.dumps(
            {k: v for k, v in act.items() if k != "action"})[:80]
        _progress(f"step {step + 1}: {action} — {detail}")
        err = None
        try:
            if action == "click":
                click_norm(act.get("x", 500), act.get("y", 500), size)
            elif action == "type" and isinstance(act.get("text"), str):
                type_text(act["text"])
            elif action == "key":
                key_press(str(act.get("key", "enter")))
            elif action == "scroll":
                scroll(act.get("dy", 400))
            elif action == "done":
                return _finish({"status": "ok", "code": "task_done",
                                "message": str(act.get("message")
                                               or "Done.")})
            elif action == "fail":
                return _finish({"status": "unsupported",
                                "code": "task_failed",
                                "message": str(act.get("message")
                                               or "Failed.")})
            else:
                history[-1] = f"unknown:{action}"
        except Exception as e:
            err = str(e)
            history[-1] = f"{action}:ERR {e}"
        _step_log({"task": task_id, "goal": goal, "step": step + 1,
                   "action": act, "err": err,
                   "t": time.time() - start})
        # Verify only where it pays: clicks/keys change the world;
        # type/scroll are mechanical, and a verify call costs as much
        # as the action itself.
        if action not in ("click", "key"):
            continue
        time.sleep(1.0)
        try:
            # No "just did X" — knowing what was attempted primes the
            # model to agree. Judge goal vs frame only; the frame then
            # becomes the next step's shot (fetched ~0.2s ago anyway).
            pending_shot = (shot_b64(), time.time())
            v = ollama_chat([
                {"role": "system", "content": VERIFY_SYS},
                {"role": "user", "content": f"Goal: {goal}",
                 "images": [pending_shot[0]]}])
            vv = _parse_action(v)
            _step_log({"task": task_id, "step": step + 1,
                       "verify": vv})
            if vv.get("done"):
                return _finish({"status": "ok", "code": "task_done",
                                "message": str(vv.get("message")
                                               or "Done.")})
        except Exception:
            pass
        if len(history) >= 3 and history[-3:] == [action] * 3:
            return _finish({"status": "unknown", "code": "stuck",
                            "message": f"Kept repeating "
                                       f"'{json.dumps(act)[:60]}' "
                                       "without progress."})
        time.sleep(0.2)
    return _finish({"status": "unknown", "code": "step_cap",
                    "message": "Hit the step cap without finishing."})


def main():
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        r = _result("invalid", "Empty task.")
        print(json.dumps(r))
        return 0
    text = sys.argv[1].strip()
    _progress(f"heard: {text[:80]}")

    r = None
    # Shared grammar: utterance -> intent (agent/intents.py). The
    # executors below are macOS-specific (desktop `open`, helper RPC,
    # devin CLI) — the parsing never forks per-OS.
    via, recalled = None, None
    intent = intents.parse(text)
    if intent:
        via = "grammar"
    else:
        # Route memory: the controller's ledger may already know this
        # paraphrase — a proven recipe costs nothing to reuse.
        intent, recalled = intents.route_hint()
        if intent:
            via = "recall"
    if intent is None:
        # Small model gets one shot at the fixed intent enum before
        # the VLM tier pays real steps.
        _progress("routing request")
        intent = classify_intent(text)
        via = "router" if intent else None
    kind = intent["kind"] if intent else None
    if kind == "devin":
        r = devin_task(intent["text"])
    elif kind == "youtube_play":
        # Jump straight to the results page; the VLM only has to click
        # the first result (1-2 model calls instead of ~8 for
        # site->search->type->submit->click).
        q = intent["q"]
        url = ("https://www.youtube.com/results?search_query="
               + urllib.parse.quote(q))
        _progress(f"opening youtube results for {q!r}")
        subprocess.run(["open", url], timeout=15)
        time.sleep(2)
        r = vlm_task("On the YouTube results page, click the first "
                     "video result, then confirm the video is "
                     "actually playing (not paused, not just open).")
    elif kind == "search":
        q = intent["q"]
        url = ("https://www.google.com/search?q="
               + urllib.parse.quote(q))
        _progress(f"opening google results for {q!r}")
        subprocess.run(["open", url], timeout=15)
        time.sleep(2)
        r = vlm_task(
            "On the Google results page, click the result "
            f"link that best matches {q!r} (skip ads and "
            "maps/sponsored panels).")
    elif kind == "open":
        r = open_thing(intent["thing"])
        if r["status"] == "fail":
            # "open youtube and play X" — still do the
            # deterministic half before the VLM takes over
            head = re.split(r"\band\b", intent["thing"])[0].strip()
            if head != intent["thing"]:
                open_thing(head)
    elif kind == "go_to":
        r = open_thing(intent["thing"], prefer_url=True)
    # Recipe misses escalate to the VLM tier — except devin recipes,
    # whose failures are already honest answers.
    if r is None or (r["status"] == "fail"
                     and r["code"] in ("not_found", "unsupported")):
        r = vlm_task(text)
    elif intent:
        # Echo the resolution so the ledger can recall this route for
        # future paraphrases (and trace feedback back to its source).
        r["resolved"] = {"via": via, "intent": intent}
        if recalled:
            r["recalled"] = recalled
    print(json.dumps(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
