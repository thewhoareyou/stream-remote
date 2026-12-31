#!/usr/bin/env python3
"""Guided grant flow for streamremote-helper — runs detached on the Mac.

The helper's `request` op fires the native TCC prompts (which create
the list entries AND offer an "Open System Settings" button that lands
on the helper's row highlighted). This guide sequences the rest: one
grant at a time, exact wording, polling — with the helper bounced on
failure so the TCC per-process cache can't mask a fresh toggle.

At most 3 tries per grant, then it moves on and reports what got
skipped.
"""

import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import macos_helper  # noqa: E402

STEPS = [
    ("screen_recording", "Screen Recording",
     "x-apple.systempreferences:com.apple.preference.security"
     "?Privacy_ScreenCapture"),
    ("accessibility", "Accessibility",
     "x-apple.systempreferences:com.apple.preference.security"
     "?Privacy_Accessibility"),
]
MAX_TRIES = 3


def _ask(title, msg, buttons=("OK", "Skip")):
    btns = ",".join(f'"{b}"' for b in buttons)
    r = subprocess.run(
        ["osascript", "-e",
         f'display alert "{title}" message "{msg}" '
         f'buttons {{{btns}}} default button 1'],
        capture_output=True, text=True, timeout=600)
    return r.stdout.strip().endswith(f"button returned:{buttons[0]}")


def _granted(field):
    try:
        st = macos_helper.rpc({"op": "status"}, timeout=5)
        return bool(st.get(field))
    except Exception:
        return False


def _bounce():
    """Fresh process = fresh TCC read (the cache lives per-process)."""
    subprocess.run(["launchctl", "kickstart", "-k",
                    f"gui/{os.getuid()}/{macos_helper.SERVICE}"],
                   capture_output=True)
    time.sleep(1.0)
    for _ in range(32):
        if macos_helper.ping():
            return
        time.sleep(0.25)


def _wait(field, secs=12):
    end = time.time() + secs
    while time.time() < end:
        if _granted(field):
            return True
        time.sleep(2)
    return False


def main():
    # Fire the native prompts — they create the list entries and their
    # "Open System Settings" button deep-links to the right row.
    try:
        macos_helper.rpc({"op": "request"}, timeout=5)
    except Exception:
        pass

    done, skipped = [], []
    for n, (field, pane_name, url) in enumerate(STEPS, 1):
        if _granted(field):
            done.append(pane_name)
            continue
        for attempt in range(1, MAX_TRIES + 1):
            if attempt == 1:
                subprocess.Popen(["open", url],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                time.sleep(0.7)
            if not _ask(
                    f"stream-remote — {pane_name} ({attempt}/{MAX_TRIES})",
                    "Turn ON the switch next to "
                    "'streamremote-helper'.\\n\\n"
                    "If the system permission dialog is still up, its "
                    "'Open System Settings' button lands right on the "
                    "row.\\n\\nClick OK once flipped — I'll check."):
                skipped.append(pane_name)
                break
            if _wait(field):
                done.append(pane_name)
                break
            _bounce()          # stale per-process cache can hide a
            if _wait(field):   # fresh toggle — reread after restart
                done.append(pane_name)
                break
            if attempt == MAX_TRIES:
                skipped.append(pane_name)
                _ask("stream-remote setup",
                     f"Gave up on {pane_name} after {MAX_TRIES} "
                     "tries. You can retry the grant flow any time.")
                break
            if not _ask("stream-remote setup",
                        f"Still reads OFF — is the toggle next to "
                        f"'streamremote-helper' under {pane_name} "
                        "really ON?", ("Retry", "Skip")):
                skipped.append(pane_name)
                break

    if skipped:
        _ask("stream-remote setup",
             f"Skipped: {', '.join(skipped)} — the VLM tier won't "
             "have those powers until granted.")
    else:
        _ask("stream-remote setup", "All set — streamremote-helper "
             "has both grants.")


if __name__ == "__main__":
    main()
