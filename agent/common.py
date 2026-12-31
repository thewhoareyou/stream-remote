#!/usr/bin/env python3
"""Shared VLM task loop + ollama plumbing for both platform agents.

agent.py (Firefox/marionette) and macos_agent.py (desktop helper) run
the SAME loop — these pieces once lived in both files and silently
diverged (the Mac verify prompt kept a 'Just did' prime after the XPS
lost it). One definition lives here; per-OS behavior is a driver:

    drv.SYS        str   — the action catalog the model may emit
    drv.shot()     -> b64 image
    drv.guard_key()      -> frame identity (URL on Firefox, None on
                          desktop) — used for verify-shot reuse
    drv.act(act)   -> True if a physical action ran, False if unknown;
                      raises on actuation error
    drv.context(key) -> extra user-message line given the just-read
                        guard key ("Current URL: ..."), "" when
                        meaningless
    drv.progress(line), drv.log(rec)
"""
import base64
import http.client
import json
import re
import ssl
import struct
import time

import intents

VERIFY_SYS = ("Look at the screenshot. Reply ONLY with "
              "{\"done\":true,\"message\":\"what was achieved, "
              "in <=8 words\"} if the goal is visibly achieved — "
              "for playback goals that means a video actually "
              "playing, not just a page open or a paused frame — "
              "otherwise {\"done\":false}.")


def ollama_chat(messages, ollama, model, timeout=240):
    m = re.match(r"(https?)://([^/:]+)(?::(\d+))?", ollama)
    scheme, host, port = m.group(1), m.group(2), int(m.group(3) or 443)
    conn = (http.client.HTTPSConnection if scheme == "https"
            else http.client.HTTPConnection)(
        host, port, timeout=timeout,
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


def classify_intent(text, ollama, model):
    """Small-model fuzzy route: on a grammar miss, the local model maps
    the utterance into the FIXED intent enum only — it can never invent
    an action. Anything odd returns None and the VLM tier decides."""
    try:
        out = ollama_chat([
            {"role": "system", "content": intents.CLASSIFY_SYS},
            {"role": "user", "content": text}], ollama, model)
    except Exception:
        return None
    return intents.parse_classify_reply(out)


def resolve_intent(text, ollama, model, progress=lambda _s: None):
    """The shared routing order every host uses — regex grammar, then
    the controller's route-memory hint, then the model router. Returns
    (intent, via, recalled_src); intent may be None (VLM tier)."""
    intent = intents.parse(text)
    if intent:
        return intent, "grammar", None
    intent, recalled = intents.route_hint()
    if intent:
        return intent, "recall", recalled
    # The small model gets one shot at the fixed intent enum before
    # the VLM tier pays real steps.
    progress("routing request")
    intent = classify_intent(text, ollama, model)
    return intent, ("router" if intent else None), None


def parse_action(raw):
    return json.loads(raw.strip().removeprefix("```json")
                      .removesuffix("```").strip())


def png_size(b64):
    """PNG IHDR width/height."""
    raw = base64.b64decode(b64)
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        return {"w": 1440, "h": 900}
    w, h = struct.unpack(">II", raw[16:24])
    return {"w": w, "h": h}


def vlm_task(drv, goal, *, max_steps=10, step_timeout=120.0):
    """Drive `drv` under the pointer model until done/fail/timeout.

    Returns (result_dict, spend_dict). The verify call sees only goal
    vs frame — never what was attempted (self-agreement bias); the
    verified frame is reused as the next step's shot when it's still
    the same guard_key and under 2s old.
    """
    spend = {"shot": 0.0, "model": 0.0, "act": 0.0, "verify": 0.0}
    history = []
    start = time.time()
    next_shot = next_key = next_t = None

    def res(status, code, message):
        spend["elapsed"] = time.time() - start
        return ({"status": status, "code": code, "message": message},
                spend)

    for step in range(max_steps):
        if time.time() - start > step_timeout:
            return res("unknown", "timeout", "Ran out of time mid-task.")
        t0 = time.time()
        try:
            key = drv.guard_key()
            if (next_shot is not None and key == next_key
                    and time.time() - next_t < 2.0):
                shot = next_shot
            else:
                shot = drv.shot()
                # A navigation can complete during the capture itself —
                # re-read the guard so the prompt names the actual page.
                key = drv.guard_key()
        except Exception as e:
            return res("unknown", "shot_failed", f"Screenshot failed: {e}")
        next_shot = next_key = next_t = None
        t_shot = time.time()
        spend["shot"] += t_shot - t0
        ctx = drv.context(key)
        msg = [{"role": "system", "content": drv.SYS},
               {"role": "user",
                "content": (f"Goal: {goal}\n" + ctx +
                            f"Actions so far: {json.dumps(history) or '[]'}"
                            "\nReply with ONE JSON action."),
                "images": [shot]}]
        try:
            raw = ollama_chat(msg, drv.ollama, drv.model)
        except Exception as e:
            return res("unknown", "model_failed",
                       f"Pointer model failed: {e}")
        t_model = time.time()
        spend["model"] += t_model - t_shot
        try:
            act = parse_action(raw)
        except Exception:
            act = {"action": "fail",
                   "message": f"unparsable reply: {raw[:120]}"}
        action = act.get("action")
        history.append(action)
        why = act.get("why")
        drv.progress(f"step {step + 1}: {action}"
                     + (f" — {why}" if why else ""))
        drv.log({"goal": goal, "step": step + 1, "action": act,
                 "err": None, "t": round(time.time() - start, 1),
                 "ms": {"shot": round((t_shot - t0) * 1000),
                        "model": round((t_model - t_shot) * 1000)}})
        if action == "done":
            return res("ok", "task_done",
                       str(act.get("message") or "Done."))
        if action == "fail":
            return res("unsupported", "task_failed",
                       str(act.get("message") or "Failed."))
        try:
            if not drv.act(act):
                history[-1] = f"unknown:{action}"
        except Exception as e:
            history[-1] = f"{action}:ERR {e}"
        spend["act"] += time.time() - t_model
        # Verify only after consequential actions (click/key) —
        # type/scroll/navigate rarely complete a goal and each check
        # costs a model call.
        if action in ("click", "key"):
            time.sleep(1.0)
            tv = time.time()
            try:
                # Key BEFORE the frame: a navigation landing mid-capture
                # then mismatches the stored key next step and forces a
                # fresh shot — never pairs a new page with a stale frame.
                key2 = drv.guard_key()
                shot2 = drv.shot()
                t2 = time.time()
                v = ollama_chat(
                    [{"role": "system", "content": VERIFY_SYS},
                     {"role": "user", "content": f"Goal: {goal}",
                      "images": [shot2]}],
                    drv.ollama, drv.model)
                spend["verify"] += time.time() - tv
                vv = parse_action(v)
                drv.log({"step": step + 1, "verify": vv,
                         "ms": {"verify": round(
                             (time.time() - tv) * 1000)}})
                if vv.get("done"):
                    return res("ok", "task_done",
                               str(vv.get("message") or "Done."))
                next_shot, next_key, next_t = shot2, key2, t2
            except Exception:
                pass
        # same action 3x in a row = stuck in a loop — report honestly,
        # NOT as success (a stuck loop is not a verified completion)
        if len(history) >= 3 and history[-3:] == [action] * 3:
            return res("unknown", "stuck",
                       f"Kept repeating '{json.dumps(act)[:60]}' "
                       "without progress.")
        time.sleep(0.2)
    return res("unknown", "step_cap",
               "Hit the step cap without finishing.")
