#!/usr/bin/env python3
"""Client for streamremote-helper — the single TCC-granted broker binary.

The helper owns Screen Recording + Accessibility and serves capture /
click / type / scroll / key / status / request over a unix socket.
Peers must send the shared key from run/helper.key (0600) and connect
from the same uid — the same trust boundary as the bearer token.
"""

import json
import os
import socket
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOCK = os.path.join(ROOT, "run", "helper.sock")
KEY_FILE = os.path.join(ROOT, "run", "helper.key")
SERVICE = "com.streamremote.helper"


def _key():
    try:
        with open(KEY_FILE) as f:
            return f.read().strip()
    except OSError:
        return None


def rpc(req, timeout=30):
    k = _key()
    if k:
        req = dict(req, key=k)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(SOCK)
        s.sendall(json.dumps(req).encode())
        s.shutdown(socket.SHUT_WR)
        out = b""
        while True:
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            out += chunk
    finally:
        s.close()
    return json.loads(out)


def ping():
    try:
        return rpc({"op": "ping"}, timeout=5).get("ok") is True
    except Exception:
        return False


def ensure():
    """True if the helper answers; tries a launchd kickstart first."""
    if ping():
        return True
    uid = os.getuid()
    subprocess.run(
        ["launchctl", "kickstart", "-k",
         f"gui/{uid}/{SERVICE}"],
        capture_output=True, timeout=10)
    for _ in range(20):
        if ping():
            return True
        time.sleep(0.25)
    return False
