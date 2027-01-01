#!/usr/bin/env python3
"""Tailscale Serve route for the controller: find it, or add one.

One implementation for every front end: the Linux setup window imports
it, the Mac window and the installers run it.

  tailscale_serve.py --status [--json]   report the route (no changes)
  tailscale_serve.py --enable [--json]   add a route if none exists
  tailscale_serve.py --offer             installer step: ask y/N first

Rules:
- Only ever ADDS a tailnet-only HTTPS listener on a port nothing else
  uses. Existing Serve routes (other services on 443/8443/...) are
  never modified, and Funnel (public internet) is never turned on.
- The upstream matches how the controller listens: plain HTTP on
  loopback, or its own self-signed HTTPS (https+insecure — Serve
  terminates the phone's TLS with a real Tailscale certificate).
- --enable is only run on an explicit user action (button / y prompt).
"""
import json
import os
import shutil
import subprocess
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CANDIDATE_PORTS = (8999, 9443, 10443, 11443, 12443)
TS_PATHS = ("/usr/bin/tailscale", "/usr/local/bin/tailscale",
            "/opt/homebrew/bin/tailscale", "/snap/bin/tailscale",
            "/Applications/Tailscale.app/Contents/MacOS/Tailscale")


# ---------- pure logic (unit-tested) ----------

def our_proxies(port):
    out = set()
    for scheme in ("http", "https+insecure"):
        for host in ("127.0.0.1", "localhost"):
            base = f"{scheme}://{host}:{port}"
            out |= {base, base + "/"}
    return out


def upstream(port, tls):
    return f"{'https+insecure' if tls else 'http'}://127.0.0.1:{port}"


def route_from_config(cfg, port):
    """The phone-facing URL of THE Serve route whose root proxies to
    this controller. Funnel, non-HTTPS listeners, other services and
    ambiguity (two matching routes) all give None — never guess."""
    if not isinstance(cfg, dict):
        return None
    tcp = cfg.get("TCP") or {}
    funnel = cfg.get("AllowFunnel") or {}
    ours = our_proxies(port)
    found = set()
    for key, site in (cfg.get("Web") or {}).items():
        host, _, p = key.rpartition(":")
        if not host.endswith(".ts.net") or not p.isdigit():
            continue
        if not isinstance(tcp.get(p), dict) or tcp[p].get("HTTPS") is not True:
            continue
        if funnel.get(key):
            continue
        handlers = (site or {}).get("Handlers") or {}
        if ((handlers.get("/") or {}).get("Proxy")) in ours:
            found.add("https://" + host if p == "443" else "https://" + key)
    return found.pop() if len(found) == 1 else None


def pick_port(cfg, candidates=CANDIDATE_PORTS):
    """First candidate with no existing listener (Serve TCP or Web)."""
    used = set((cfg or {}).get("TCP") or {})
    for key in ((cfg or {}).get("Web") or {}):
        used.add(key.rpartition(":")[2])
    return next((c for c in candidates if str(c) not in used), None)


# ---------- tailscale CLI ----------

def find_tailscale():
    return shutil.which("tailscale") or next(
        (p for p in TS_PATHS if os.path.exists(p)), None)


def _run(exe, *args, timeout=15):
    return subprocess.run([exe, *args], capture_output=True, text=True,
                          timeout=timeout)


def is_running(exe):
    try:
        out = _run(exe, "status", "--json")
        return json.loads(out.stdout).get("BackendState") == "Running"
    except Exception:
        return False


def serve_config(exe):
    try:
        out = _run(exe, "serve", "status", "--json")
        if out.returncode != 0:
            return None
        return json.loads(out.stdout or "{}")
    except Exception:
        return None


# ---------- controller settings ----------

def env_vars():
    cands = []
    if os.environ.get("STREAM_REMOTE_ENV"):
        cands.append(os.environ["STREAM_REMOTE_ENV"])
    home = os.path.expanduser("~")
    cands += [os.path.join(os.environ.get("XDG_CONFIG_HOME",
                                          os.path.join(home, ".config")),
                           "stream-remote", "controller.env"),
              os.path.join(REPO, "deploy", "macos", "controller.env"),
              os.path.join(REPO, "deploy", "controller.env"),
              os.path.join(home, "stream-remote", "deploy", "macos",
                           "controller.env"),
              os.path.join(home, "Code", "stream-remote", "deploy", "macos",
                           "controller.env"),
              os.path.join(home, "stream-remote", "deploy", "controller.env")]
    env = next((c for c in cands if os.path.exists(c)), None)
    out = {}
    if env:
        for line in open(env):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip()
    return out


def controller_port_tls():
    env = env_vars()
    return (env.get("STREAM_REMOTE_PORT", "8787"),
            bool(env.get("STREAM_REMOTE_TLS_CERT")))


# ---------- actions ----------

def status(port=None):
    """(state, url, message). state: route | none | unavailable."""
    if port is None:
        port, _ = controller_port_tls()
    exe = find_tailscale()
    if not exe:
        return "unavailable", None, "Tailscale isn't installed."
    if not is_running(exe):
        return "unavailable", None, ("Tailscale isn't connected. Open "
                                     "Tailscale and sign in first.")
    url = route_from_config(serve_config(exe), port)
    if url:
        return "route", url, "Reachable over Tailscale at " + url
    return "none", None, "Tailscale is connected but not set up for Stream Remote."


def enable(port=None, tls=None):
    """(ok, url, message). Adds a route only if none exists."""
    if port is None or tls is None:
        p, t = controller_port_tls()
        port = p if port is None else port
        tls = t if tls is None else tls
    state, url, msg = status(port)
    if state != "none":
        return state == "route", url, msg
    exe = find_tailscale()
    cfg = serve_config(exe) or {}
    new_port = pick_port(cfg)
    if new_port is None:
        return False, None, "No free Serve port among " + ", ".join(
            map(str, CANDIDATE_PORTS))
    try:
        out = _run(exe, "serve", "--bg", f"--https={new_port}",
                   upstream(port, tls), timeout=30)
        text = (out.stdout or "") + (out.stderr or "")
    except subprocess.TimeoutExpired as e:
        text = ((e.stdout or b"").decode(errors="replace")
                if isinstance(e.stdout, bytes) else (e.stdout or ""))
    low = text.lower()
    if "login.tailscale.com" in low or "not enabled" in low:
        link = next((w for w in text.split() if "login.tailscale.com" in w), "")
        return False, None, ("Turn on HTTPS for your tailnet first"
                             + (f": {link}" if link else
                                " (Tailscale admin console → DNS → HTTPS "
                                "Certificates)") + ", then try again.")
    if "access denied" in low or "operator" in low or "permission" in low:
        return False, None, ("Tailscale needs permission once. Run: "
                             f"sudo tailscale set --operator={os.environ.get('USER', '$USER')}"
                             " — then try again.")
    url = route_from_config(serve_config(exe), port)
    if url:
        return True, url, "Reachable over Tailscale at " + url
    return False, None, ("tailscale serve didn't create the route: "
                         + (text.strip().splitlines() or ["no output"])[-1])


def offer():
    """Installer step. Optional, so it always returns 0. Asks before
    changing anything; without a terminal it only explains."""
    state, url, msg = status()
    if state == "route":
        print(msg)
    elif state == "unavailable":
        print(f"Tailscale: {msg} Optional: Tailscale lets the phone "
              "work away from home.")
    elif not sys.stdin.isatty():
        print("Tailscale is connected. To use the remote away from home, "
              "click 'Set up Tailscale access' in the pairing window.")
    else:
        try:
            ans = input("Tailscale is connected. Let paired phones reach "
                        "this computer from anywhere on your tailnet, "
                        "including mobile data? (tailnet only, never "
                        "public) [y/N]: ")
        except EOFError:
            ans = ""
        if ans.strip().lower() in ("y", "yes"):
            print(enable()[2])
        else:
            print("Skipped. You can turn it on later from the pairing "
                  "window.")
    return 0


def main(argv):
    as_json = "--json" in argv
    if "--offer" in argv:
        return offer()
    if "--enable" in argv:
        ok, url, msg = enable()
        res = {"ok": ok, "url": url, "message": msg}
    elif "--status" in argv:
        state, url, msg = status()
        res = {"ok": state == "route", "state": state, "url": url,
               "message": msg}
    else:
        print(__doc__.strip())
        return 2
    print(json.dumps(res) if as_json else res["message"])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
