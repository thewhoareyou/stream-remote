#!/usr/bin/env python3
"""macOS permission probe + request helper for stream-remote.

All grants funnel through one binary: streamremote-helper (its own
LaunchAgent, so it IS the TCC-responsible process). Probes ask the
helper to report its own trust status; --request asks it to pop the
native macOS grant dialogs — no clipboard/file-picker dance.

--check    {"helper_installed", "screen_recording", "accessibility"}
--request  prompts the native dialogs for whichever grant is missing
--install  runs deploy/macos/install-helper.sh (build + bootstrap)
"""

import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import macos_helper  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELPER_BIN = os.path.join(ROOT, "deploy", "macos", "bin",
                          "streamremote-helper")
INSTALL = os.path.join(ROOT, "deploy", "macos", "install-helper.sh")
GUIDE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "macos_grant_guide.py")


def _status():
    try:
        return macos_helper.rpc({"op": "status"})
    except Exception:
        return None


def check():
    if not os.path.exists(HELPER_BIN):
        return {"helper_installed": False,
                "screen_recording": False, "accessibility": False}
    if not macos_helper.ensure():
        return {"helper_installed": False, "helper_running": False,
                "screen_recording": False, "accessibility": False}
    # TCC caches per-process in BOTH directions — a toggle flipped
    # after the helper started won't show until it restarts. A probe
    # should be definitive: bounce the helper, then read.
    subprocess.run(["launchctl", "kickstart", "-k",
                    f"gui/{os.getuid()}/{macos_helper.SERVICE}"],
                   capture_output=True)
    time.sleep(1.0)
    for _ in range(32):  # up to ~8s for the rebinding socket
        if macos_helper.ping():
            break
        time.sleep(0.25)
    st = _status()
    for _ in range(3):
        if st is not None:
            break
        time.sleep(0.4)
        st = _status()
    if st is None:
        return {"helper_installed": True, "helper_running": False,
                "screen_recording": False, "accessibility": False}
    return {"helper_installed": True, "helper_running": True,
            "screen_recording": bool(st.get("screen_recording")),
            "accessibility": bool(st.get("accessibility"))}


def request():
    if not os.path.exists(HELPER_BIN) or not macos_helper.ensure():
        return {"requested": None, "all_granted": False,
                "helper_missing": True,
                "message": "Helper isn't installed yet — run the"
                           " install step first."}
    st = _status() or {}
    missing = [f for f in ("screen_recording", "accessibility")
               if not st.get(f)]
    if not missing:
        return {"requested": None, "all_granted": True,
                "message": "All grants already in place."}
    # Detached guide: sequenced alerts + pane opening + polls until
    # each toggle is actually flipped.
    subprocess.Popen(
        [sys.executable, GUIDE],
        stdout=open("/tmp/stream-remote-guide.log", "w"),
        stderr=subprocess.STDOUT, start_new_session=True)
    return {"requested": missing, "all_granted": False,
            "message": "A step-by-step guide is on the Mac's screen —"
                       " turn ON 'streamremote-helper' in each pane."}


def install():
    proc = subprocess.run(["bash", INSTALL],
                          capture_output=True, text=True, timeout=300)
    tail = (proc.stdout + proc.stderr).strip().splitlines()[-12:]
    ok = proc.returncode == 0 and os.path.exists(HELPER_BIN)
    return {"installed": ok,
            "log": "\n".join(tail)}


if __name__ == "__main__":
    if "--install" in sys.argv:
        print(json.dumps(install()))
    elif "--request" in sys.argv:
        print(json.dumps(request()))
    else:
        print(json.dumps(check()))
