#!/usr/bin/env python3
"""stream-remote agent — freeform task executor.

Escalation path for utterances that miss the phrase table. Known
shapes run deterministic recipes; anything else runs a bounded
screenshot -> point -> click loop against the managed Firefox via
marionette. Scope: the managed browser window only — marionette can
not actuate anything outside it.

Model: a pointer VLM (holo-3.1:4b) served by Ollama — same machine, or
anywhere reachable (e.g. tailscale serve on a faster box).

Env:
  STREAM_REMOTE_OLLAMA   base URL (default http://127.0.0.1:11434)
  STREAM_REMOTE_MODEL    pointer model (default ahmadwaqar/holo-3.1:4b)
"""
import base64
import http.client
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import intents

OLLAMA = os.environ.get("STREAM_REMOTE_OLLAMA", "http://127.0.0.1:11434")
MODEL = os.environ.get("STREAM_REMOTE_MODEL", "ahmadwaqar/holo-3.1:4b")
HOST = "127.0.0.1"
PORT = int(os.environ.get("STREAM_REMOTE_MARIONETTE_PORT", "2828"))

MAX_STEPS = 10
STEP_TIMEOUT = 120.0

_PROGRESS = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"),
    "stream-remote", "agent-progress")
_TRANSCRIPT = _PROGRESS + "-transcript.jsonl"
_TASK = None
# Phone-generated interaction id — ties this task run back to the
# utterance/command in the controller's interaction ledger.
_INTERACTION = os.environ.get("STREAM_REMOTE_INTERACTION", "")


def _progress(line):
    try:
        os.makedirs(os.path.dirname(_PROGRESS), exist_ok=True)
        with open(_PROGRESS, "w") as f:
            f.write(json.dumps({"line": line, "ts": time.time()}))
    except OSError:
        pass


def _transcript(rec):
    rec["task"] = _TASK
    if _INTERACTION:
        rec["interaction"] = _INTERACTION
    try:
        with open(_TRANSCRIPT, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


_SPEND = {}


def _finish(r):
    if _SPEND:
        r["timing_ms"] = {k: round(v * 1000) for k, v in _SPEND.items()}
        r["timing_ms"]["elapsed"] = round(
            (time.time() - (_TASK or 0)) * 1000)
    if _INTERACTION:
        r["interaction"] = _INTERACTION
    _transcript({"done": True, "result": r,
                 "elapsed": round(time.time() - (_TASK or 0), 1)})
    _progress(str(r.get("message") or ""))
    return r


SYS = """You control one Firefox browser window via actions.
Reply with ONE JSON object only. Actions:
{"action":"click","x":0-1000,"y":0-1000}  normalized coords, top-left origin
{"action":"navigate","url":"https://..."}
{"action":"type","text":"..."}  types into the focused field
{"action":"key","key":"enter|escape|tab|backspace"}
{"action":"scroll","dy":-500..500}
{"action":"done","message":"short result sentence"}
{"action":"fail","message":"why it cannot be done"}
Every action object MUST also carry "why":"the UI target you intend
(e.g. 'first video thumbnail')" — a few words, for the user log.
Rules: act once per reply; when the goal names a website, navigate to
its domain (e.g. youtube.com) instead of hunting for shortcut icons or
tiles — about: pages ignore page clicks entirely; the browser toolbar
and address bar are never clickable (use navigate); click the center
of the target; when the goal is visibly achieved, reply done."""

VERIFY_SYS = ("Look at the screenshot. Reply ONLY with "
              "{\"done\":true,\"message\":\"what was achieved, "
              "in <=8 words\"} if the goal is visibly achieved, "
              "otherwise {\"done\":false}.")


# ---------- marionette ----------

def _rp(s, b):
    while b":" not in b:
        c = s.recv(65536)
        if not c:
            raise EOFError("marionette closed")
        b += c
    h, _, r = b.partition(b":")
    n = int(h)
    while len(r) < n:
        c = s.recv(65536)
        if not c:
            raise EOFError("marionette closed mid-packet")
        r += c
    return json.loads(r[:n]), r[n:]


class Marionette:
    def __init__(self):
        # A task can arrive seconds after a browser (re)launch — the
        # marionette port only accepts once Firefox is fully up. Retry
        # connects for a while before declaring it unreachable.
        self.s = None
        err = None
        for _ in range(60):
            try:
                self.s = socket.create_connection((HOST, PORT),
                                                  timeout=10)
                break
            except OSError as e:
                err = e
                time.sleep(1)
        if self.s is None:
            raise err or ConnectionError("marionette unreachable")
        self.s.settimeout(60)
        self.b = b""
        self.mid = 0
        _, self.b = _rp(self.s, self.b)
        self.cmd("WebDriver:NewSession", {"capabilities": {}})

    def cmd(self, name, params=None):
        self.mid += 1
        body = json.dumps([0, self.mid, name, params or {}]).encode()
        self.s.sendall(str(len(body)).encode() + b":" + body)
        while True:
            pk, self.b = _rp(self.s, self.b)
            if pk[0] == 1:
                if pk[2] is not None:
                    raise RuntimeError(f"{name}: {pk[2]}")
                return pk[3]

    def switch_content_tab(self):
        hs = self.cmd("WebDriver:GetWindowHandles")
        hs = hs.get("value", hs) if isinstance(hs, dict) else hs
        best = first = None
        for h in hs:
            try:
                self.cmd("WebDriver:SwitchToWindow", {"handle": h})
                url = self.cmd("WebDriver:GetCurrentURL").get("value", "")
            except Exception:
                continue
            if first is None:
                first = h
            if url.startswith("http"):
                best = h
        target = best or first or self._new_tab()
        if target is None:
            raise RuntimeError("no content tab")
        self.cmd("WebDriver:SwitchToWindow", {"handle": target})

    def _new_tab(self):
        for kind in ("tab", "window"):
            try:
                r = self.cmd("WebDriver:NewWindow",
                             {"type": kind, "focus": True})
            except Exception:
                continue
            v = r.get("value", r) if isinstance(r, dict) else {}
            if isinstance(v, dict) and v.get("handle"):
                return v["handle"]
        return None

    def url(self):
        return self.cmd("WebDriver:GetCurrentURL").get("value", "")

    def nav(self, url):
        self.cmd("WebDriver:Navigate", {"url": url})

    def shot_b64(self):
        shot = self.cmd("WebDriver:TakeScreenshot",
                        {"full": False}).get("value", "")
        # The pointer model only needs to point — a narrower frame means
        # proportionally fewer vision tokens and faster prompt eval.
        # Normalized 0-1000 coords still map to the real viewport.
        try:
            import io as _io
            from PIL import Image
            im = Image.open(_io.BytesIO(base64.b64decode(shot)))
            if im.width > 640:
                im = im.resize(
                    (640, round(im.height * 640 / im.width)),
                    Image.LANCZOS)
            buf = _io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG", quality=85)
            return base64.b64encode(buf.getvalue()).decode()
        except Exception:
            return shot

    def eval(self, script, timeout_ms=15000):
        r = self.cmd("WebDriver:ExecuteAsyncScript", {
            "script": script, "args": [], "scriptTimeout": timeout_ms})
        return r.get("value")

    def probe(self, expr):
        """Wrap an IIFE expression in the async done() call."""
        return self.eval(
            "const d=arguments[arguments.length-1];"
            f"d(({expr})());")

    def viewport(self):
        r = self.eval(
            "const d=arguments[arguments.length-1];"
            "d({w:innerWidth,h:innerHeight});")
        return r or {"w": 1280, "h": 800}

    def click_norm(self, nx, ny):
        v = self.viewport()
        px = int(max(0, min(1000, nx)) / 1000 * v["w"])
        py = int(max(0, min(1000, ny)) / 1000 * v["h"])
        self.cmd("WebDriver:PerformActions", {"actions": [{
            "type": "pointer", "id": "m",
            "parameters": {"pointerType": "mouse"},
            "actions": [
                {"type": "pointerMove", "duration": 0, "x": px, "y": py},
                {"type": "pointerDown", "button": 0},
                {"type": "pointerUp", "button": 0}]}]})

    def type_text(self, text):
        keys = [{"type": "keyDown", "value": ch}
                for ch in text]
        keys += [{"type": "keyUp", "value": ch} for ch in text]
        self.cmd("WebDriver:PerformActions", {"actions": [{
            "type": "key", "id": "k", "actions": keys}]})

    def key(self, name):
        kmap = {"enter": "\ue007", "escape": "\ue00c",
                "tab": "\ue004", "backspace": "\ue003"}
        val = kmap.get(name.lower(), name)
        self.cmd("WebDriver:PerformActions", {"actions": [{
            "type": "key", "id": "k", "actions": [
                {"type": "keyDown", "value": val},
                {"type": "keyUp", "value": val}]}]})

    def scroll(self, dy):
        self.eval("const d=arguments[arguments.length-1];"
                  f"window.scrollBy(0,{int(dy)});d(true);")


# ---------- ollama ----------

def ollama_chat(messages, model=MODEL):
    m = re.match(r"(https?)://([^/:]+)(?::(\d+))?", OLLAMA)
    scheme, host, port = m.group(1), m.group(2), int(m.group(3) or 443)
    conn = (http.client.HTTPSConnection if scheme == "https"
            else http.client.HTTPConnection)(
        host, port, timeout=240,
        **({"context": ssl.create_default_context()}
           if scheme == "https" else {}))
    body = json.dumps({
        "model": model, "stream": False, "format": "json",
        "options": {"temperature": 0, "num_ctx": 4096},
        "messages": messages}).encode()
    # skip_host: Ollama 403s/404s on non-localhost Host headers, and
    # conn.request() would otherwise also auto-add the tailnet host.
    conn.putrequest("POST", "/api/chat", skip_host=True)
    conn.putheader("Host", "localhost:11434")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", str(len(body)))
    conn.endheaders(body)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    if resp.status != 200:
        raise RuntimeError(f"ollama {resp.status}: {data[:200]!r}")
    return json.loads(data)["message"]["content"]


CLASSIFY_SYS = """Map the request to exactly one intent. Reply ONLY
with one JSON object, choosing from:
{"kind":"youtube_play","q":"<video/channel title>"}
  — wants a YouTube video or channel played/searched/opened
{"kind":"search","q":"<query>"}
  — web search / google / look up
{"kind":"open","thing":"<site or app name>"}
  — open/launch/start a named site or app
{"kind":"go_to","thing":"<site name>"}
  — go to / visit / navigate to a named site
{"kind":"task"}
  — needs on-screen actions, or you are unsure, or anything else
Rules: copy the user's words verbatim into q/thing — never translate,
expand, or guess content; never output actions, keys, or coordinates;
when unsure, answer task."""


def _valid_intent(d):
    """Shape-check an intent dict from an untrusted source (model output
    or the controller's recall hint). Returns a clean intent or None."""
    if not isinstance(d, dict):
        return None
    kind = d.get("kind")
    if kind in ("youtube_play", "search"):
        v = d.get("q")
        if isinstance(v, str) and 0 < len(v) <= 120:
            return {"kind": kind, "q": v}
    elif kind in ("open", "go_to"):
        v = d.get("thing")
        if isinstance(v, str):
            # Classifier often keeps the tail word: "quest diagnostics
            # site" must slug to questdiagnostics.com.
            v = re.sub(r"\s+(?:website|web ?site|site|page|app)$", "",
                       v.strip())
            if 0 < len(v) <= 80:
                return {"kind": kind, "thing": v}
    return None


def classify_intent(text):
    """Small-model fuzzy route: on a grammar miss, the local model maps
    the utterance into the FIXED intent enum only — it can never invent
    an action. Anything odd falls through to the VLM tier unchanged."""
    try:
        out = ollama_chat([
            {"role": "system", "content": CLASSIFY_SYS},
            {"role": "user", "content": text}])
        d = json.loads(out.strip()
                       .removeprefix("```json").removesuffix("```")
                       .strip())
    except Exception:
        return None
    if isinstance(d, dict) and d.get("kind") == "task":
        return None
    return _valid_intent(d)


def route_hint():
    """Controller-supplied recall: a proven recipe from a similar past
    utterance, plus the source interaction id so its feedback can be
    traced back. Validated exactly like model output."""
    raw = os.environ.get("STREAM_REMOTE_ROUTE_HINT")
    if not raw:
        return None, None
    try:
        d = json.loads(raw)
    except Exception:
        return None, None
    src = d.pop("src", None) if isinstance(d, dict) else None
    return _valid_intent(d), src if isinstance(src, str) else None


# ---------- deterministic recipes ----------

SITES = {
    "youtube": "https://www.youtube.com/",
    "twitch": "https://www.twitch.tv/",
    "netflix": "https://www.netflix.com/",
    "reddit": "https://www.reddit.com/",
    "disney+": "https://www.disneyplus.com/",
    "disney plus": "https://www.disneyplus.com/",
    "hulu": "https://www.hulu.com/",
    "gmail": "https://mail.google.com/",
    "github": "https://github.com/",
}

VIDEO_PROBE = (
    "const d=arguments[arguments.length-1];"
    "const pick=()=>{const vs=[...document.querySelectorAll('video')]"
    ".filter(v=>v.readyState>0||v.src||v.currentTime>0);"
    "return vs[0]||document.querySelector('video');};"
    "const v=pick();if(!v){d(null);return;}"
    "const t1=v.currentTime;setTimeout(()=>d({paused:v.paused,"
    "t1:Math.round(t1*10)/10,t2:Math.round(v.currentTime*10)/10}),1500);")


def _playing(m):
    v = m.eval(VIDEO_PROBE)
    return bool(v) and not v["paused"] and v["t2"] > v["t1"]


def recipe_youtube(m, query):
    _progress(f"searching youtube for {query}")
    q = re.sub(r"\s+", "+", query.strip())
    m.nav(f"https://www.youtube.com/results?search_query={q}")
    time.sleep(4)
    ok = m.eval(
        "const d=arguments[arguments.length-1];"
        "const a=document.querySelector('ytd-video-renderer "
        "a#video-title-link, a#video-title-link, ytd-video-renderer "
        "a#thumbnail');if(a){a.scrollIntoView({block:'center'});"
        "d({href:a.getAttribute('href')||''});}else d(null);")
    if not ok:
        return {"status": "unknown", "code": "no_results",
                "message": "Search opened but no result was found."}
    time.sleep(0.5)
    found = m.eval(
        "const d=arguments[arguments.length-1];"
        "const a=document.querySelector('ytd-video-renderer "
        "a#video-title-link, a#video-title-link, ytd-video-renderer "
        "a#thumbnail');if(!a){d(false);return;}"
        "const r=a.getBoundingClientRect();"
        "d({x:(r.left+r.width/2)/innerWidth*1000,"
        "y:(r.top+r.height/2)/innerHeight*1000});")
    if found:
        _progress("clicking first result")
        m.click_norm(int(found["x"]), int(found["y"]))
    time.sleep(5)
    _progress("verifying playback")
    if _playing(m):
        return {"status": "ok", "code": "playing",
                "message": f"Playing on YouTube: {query}."}
    return {"status": "unknown", "code": "playback_unverified",
            "message": "Opened the video but playback is unverified."}


def try_intent(m, intent):
    """intent -> deterministic executor, or None to escalate to the
    VLM. Executors are marionette-scoped: this host's hands only reach
    inside the managed Firefox window."""
    kind = intent["kind"]
    if kind == "youtube_play":
        return recipe_youtube(m, intent["q"])
    if kind == "search":
        q = intent["q"]
        _progress(f"opening google results for {q!r}")
        m.nav("https://www.google.com/search?q=" + urllib.parse.quote(q))
        time.sleep(2)
        return vlm_task(
            m, "On the Google results page, click the result link "
            f"that best matches {q!r} (skip ads and sponsored panels).")
    if kind in ("open", "go_to"):
        site = intent["thing"].lower()
        if site in SITES:
            m.nav(SITES[site])
            return {"status": "ok", "code": "opened",
                    "message": f"Opened {site}."}
        if re.fullmatch(r"[\w.-]+\.(com|net|org|io|dev|tv|app)", site):
            m.nav(f"https://{site}/")
            return {"status": "ok", "code": "opened",
                    "message": f"Opened {site}."}
        # "open quest diagnostics" -> questdiagnostics.com: a domain
        # guess beats a VLM click-hunt on the new-tab page. Slugs only —
        # arbitrary words must not become navigations.
        slug = re.sub(r"[^a-z0-9]", "",
                      re.sub(r"^(?:the|a|an)\s+", "", site))
        if 4 <= len(slug) <= 30 and " " in site.strip():
            m.nav(f"https://{slug}.com/")
            return {"status": "ok", "code": "opened",
                    "message": f"Opened {slug}.com (guessed domain)."}
        return None
    if kind == "devin":
        m.nav("https://devin.ai")
        return {"status": "ok", "code": "opened",
                "message": "Opened devin.ai — browser control only on "
                           "this host."}
    return None


# ---------- VLM loop ----------

def vlm_task(m, goal):
    _progress(f"asking the agent: {goal[:60]}")
    history = []
    start = time.time()
    spend = _SPEND
    spend.update({"shot": 0.0, "model": 0.0, "act": 0.0, "verify": 0.0})
    next_shot = next_shot_url = next_shot_t = None
    for step in range(MAX_STEPS):
        if time.time() - start > STEP_TIMEOUT:
            return _finish({"status": "unknown", "code": "timeout",
                            "message": "Ran out of time mid-task."})
        t0 = time.time()
        try:
            cur_url = m.url()
            fresh = (next_shot is not None
                     and cur_url == next_shot_url
                     and time.time() - next_shot_t < 2.0)
            if fresh:
                shot = next_shot
            else:
                shot = m.shot_b64()
                # A navigation can complete during the capture itself —
                # read the URL after it so the prompt names the page the
                # model is actually looking at.
                cur_url = m.url()
        except Exception as e:
            return _finish({"status": "unknown", "code": "shot_failed",
                            "message": f"Screenshot failed: {e}"})
        next_shot = next_shot_url = next_shot_t = None
        t_shot = time.time()
        spend["shot"] += t_shot - t0
        msg = [{"role": "system", "content": SYS},
               {"role": "user",
                "content": (f"Goal: {goal}\n"
                            f"Current URL: {cur_url}\n"
                            f"Actions so far: {json.dumps(history) or '[]'}"
                            "\nReply with ONE JSON action."),
                "images": [shot]}]
        try:
            raw = ollama_chat(msg)
        except Exception as e:
            return _finish({"status": "unknown", "code": "model_failed",
                            "message": f"Pointer model failed: {e}"})
        t_model = time.time()
        spend["model"] += t_model - t_shot
        try:
            act = json.loads(raw.strip().removeprefix("```json")
                             .removesuffix("```").strip())
        except Exception:
            act = {"action": "fail",
                   "message": f"unparsable reply: {raw[:120]}"}
        action = act.get("action")
        history.append(action)
        why = act.get("why")
        _progress(f"step {step + 1}: {action}"
                  + (f" — {why}" if why else ""))
        _transcript({"goal": goal, "step": step + 1, "action": act,
                     "err": None, "t": round(time.time() - start, 1),
                     "ms": {"shot": round((t_shot - t0) * 1000),
                            "model": round((t_model - t_shot) * 1000)}})
        try:
            if action == "click":
                m.click_norm(int(act.get("x", 500)),
                             int(act.get("y", 500)))
            elif action == "navigate" and isinstance(act.get("url"), str):
                u = act["url"]
                if not u.startswith("http"):
                    u = "https://" + u
                m.nav(u)
            elif action == "type" and isinstance(act.get("text"), str):
                m.type_text(act["text"])
            elif action == "key":
                m.key(str(act.get("key", "enter")))
            elif action == "scroll":
                m.scroll(int(act.get("dy", 400)))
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
            history[-1] = f"{action}:ERR {e}"
        finally:
            spend["act"] += time.time() - t_model
        # Verify only after consequential actions (click/key) —
        # type/scroll/navigate rarely complete a goal and each check
        # costs a model call.
        if action in ("click", "key"):
            time.sleep(1.0)
            tv = time.time()
            try:
                shot2 = m.shot_b64()
                shot2_url = m.url()
                shot2_t = time.time()
                v = ollama_chat([
                    {"role": "system", "content": VERIFY_SYS},
                    {"role": "user",
                     # No "just did X" — knowing what was attempted
                     # primes the model to agree. Judge goal vs frame
                     # only.
                     "content": f"Goal: {goal}",
                     "images": [shot2]}])
                spend["verify"] += time.time() - tv
                vv = json.loads(v.strip().removeprefix("```json")
                                .removesuffix("```").strip())
                _transcript({"step": step + 1, "verify": vv,
                             "ms": {"verify": round(
                                 (time.time() - tv) * 1000)}})
                # The just-verified frame is still current — reuse it as
                # the next step's shot. Identity is recorded at capture
                # time: a navigation completing during the verify call
                # would otherwise pair a new URL with an old frame.
                next_shot, next_shot_url, next_shot_t = (
                    shot2, shot2_url, shot2_t)
                if vv.get("done"):
                    return _finish({"status": "ok", "code": "task_done",
                                    "message": str(vv.get("message")
                                                   or "Done.")})
            except Exception:
                pass
        # same action 3x in a row = stuck in a loop — report honestly,
        # NOT as success (a stuck loop is not a verified completion)
        if len(history) >= 3 and history[-3:] == [action] * 3:
            return _finish({"status": "unknown", "code": "stuck",
                            "message": f"Kept repeating "
                                       f"'{json.dumps(act)[:60]}' "
                                       "without progress."})
        time.sleep(0.2)
    return _finish({"status": "unknown", "code": "step_cap",
                    "message": "Hit the step cap without finishing."})


def run(text):
    global _TASK
    _TASK = int(time.time())
    m = Marionette()
    m.switch_content_tab()
    via, recalled = None, None
    intent = intents.parse(text)
    if intent:
        via = "grammar"
    else:
        # Route memory: the controller's ledger may already know this
        # paraphrase — a proven recipe costs nothing to reuse.
        intent, recalled = route_hint()
        if intent:
            via = "recall"
    if intent is None:
        # Grammar missed — the small model gets one shot at mapping the
        # utterance to a fixed intent before the VLM tier pays real
        # steps. Cold model: this call pays the same load the first VLM
        # step would have, so it's never slower than today.
        _progress("routing request")
        intent = classify_intent(text)
        via = "router" if intent else None
    r = try_intent(m, intent) if intent else None
    if r is not None:
        # Echo the resolution so the ledger can recall this route for
        # future paraphrases (and trace feedback back to its source).
        if intent:
            r["resolved"] = {"via": via, "intent": intent}
        if recalled:
            r["recalled"] = recalled
        _finish(r)
        return r
    return vlm_task(m, text)


if __name__ == "__main__":
    goal = " ".join(sys.argv[1:]).strip() or "open youtube"
    try:
        print(json.dumps(run(goal)))
    except Exception as e:
        print(json.dumps({"status": "unknown", "code": "agent_error",
                          "message": str(e)}))
