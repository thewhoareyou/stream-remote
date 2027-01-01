#!/usr/bin/env python3
"""Install the stream-remote extension into the managed Firefox via Marionette.

Firefox is launched with --marionette by run-firefox.sh; this script connects
to 127.0.0.1:2828, opens a WebDriver session, and installs the unsigned XPI as
a temporary addon (same mechanism as about:debugging -> Load Temporary Add-on,
but scriptable and retried until the browser is ready).
"""
import json
import os
import socket
import sys
import time

HOST = "127.0.0.1"
PORT = int(os.environ.get("STREAM_REMOTE_MARIONETTE_PORT", "2828"))
XPI = next((a for a in sys.argv[1:] if not a.startswith("--")),
           os.path.join(
               os.environ.get("XDG_DATA_HOME",
                              os.path.expanduser("~/.local/share")),
               "stream-remote", "dist", "stream-remote-unsigned.xpi"))
# A signed .xpi installs PERMANENTLY (survives restarts, no marionette
# needed afterwards); an unsigned build can only ride as a temporary
# addon and must be reinstalled every launch.
PERMANENT = "--permanent" in sys.argv[1:]
DEADLINE = time.monotonic() + 60


def read_packet(sock, buf):
    while b":" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError("marionette closed connection")
        buf += chunk
    header, _, rest = buf.partition(b":")
    n = int(header)
    while len(rest) < n:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError("marionette closed mid-packet")
        rest += chunk
    return json.loads(rest[:n]), rest[n:]


def command(sock, buf, msg_id, name, params):
    body = json.dumps([0, msg_id, name, params]).encode()
    sock.sendall(str(len(body)).encode() + b":" + body)
    while True:
        pkt, buf = read_packet(sock, buf)
        if pkt[0] == 1:
            if pkt[2] is not None:
                raise RuntimeError(f"{name} failed: {pkt[2]}")
            return pkt[3], buf


deadline = DEADLINE
sock = None
while time.monotonic() < deadline:
    try:
        sock = socket.create_connection((HOST, PORT), timeout=5)
        sock.settimeout(15)
        pkt, buf = read_packet(sock, b"")
        if pkt.get("marionetteProtocol") != 3:
            raise RuntimeError(f"unexpected greeting: {pkt}")
        break
    except (OSError, EOFError, RuntimeError):
        if sock:
            sock.close()
        sock = None
        time.sleep(1)
if sock is None:
    sys.exit("timed out waiting for marionette")

try:
    msg_id = 1
    _, buf = command(sock, buf, msg_id, "WebDriver:NewSession", {"capabilities": {}})
    msg_id += 1
    result, buf = command(
        sock, buf, msg_id, "Addon:Install",
        {"path": XPI, "temporary": not PERMANENT}
    )
    print(json.dumps({"installed": result.get("value")}))
finally:
    sock.close()
