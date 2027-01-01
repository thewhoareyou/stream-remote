#!/usr/bin/env python3
"""stream-remote native messaging helper.

Firefox speaks length-prefixed UTF-8 JSON on stdin/stdout; the controller
speaks newline-delimited JSON on a unix socket. This helper only frames —
no command execution, no network listener. Diagnostics go to stderr.

Env (inherited from the managed Firefox launch):
  STREAM_REMOTE_SOCK      unix socket path
  STREAM_REMOTE_SESSION   per-session marker sent in hello
  STREAM_REMOTE_INSTALL   enrollment installation id (set by extension
                          setup; forwarded in hello)
"""
import json
import os
import select
import socket
import struct
import sys

SOCK = os.environ.get("STREAM_REMOTE_SOCK")
MARKER = os.environ.get("STREAM_REMOTE_SESSION")
INSTALL = os.environ.get("STREAM_REMOTE_INSTALL", "")
MAX_MSG = 64 * 1024
RETRY_S = 2


def diag(*a):
    print("[stream-remote-helper]", *a, file=sys.stderr)


def read_native(buf):
    """Yield (consumed, message) once a full length-prefixed msg arrives."""
    if len(buf) < 4:
        return 0, None
    (n,) = struct.unpack("<I", buf[:4])
    if n > MAX_MSG:
        raise ValueError("oversized native message")
    if len(buf) < 4 + n:
        return 0, None
    return 4 + n, buf[4:4 + n]


def read_marker():
    """Prefer the live session file over the launch-time env: the
    controller regenerates the marker per desktop session, so re-reading
    it on every connect re-auths after a controller restart."""
    marker_file = os.path.join(os.path.dirname(SOCK), "session")
    try:
        with open(marker_file) as f:
            return f.read().strip() or MARKER
    except OSError:
        return MARKER


def connect_sock(inbox):
    """Retry the controller socket forever, 2s cadence — keeps the
    Firefox port UP instead of dying and forcing the extension to
    respawn a whole new helper process each backoff. stdin stays
    drained (messages buffer for the next connection); Firefox closing
    stdin exits cleanly."""
    while True:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(SOCK)
            return s
        except OSError as e:
            diag("sock connect:", e, "— retry in", RETRY_S, "s")
        r, _, _ = select.select([sys.stdin], [], [], RETRY_S)
        if r:
            chunk = os.read(sys.stdin.fileno(), 1 << 16)
            if not chunk:
                sys.exit(0)         # firefox closed stdin -> exit
            inbox[0] += chunk
            if len(inbox[0]) > 4 * MAX_MSG:
                inbox[0] = b""
                diag("dropped buffered messages (controller down too long)")


def pump(s, inbox):
    """Bridge stdin <-> socket until either side ends. Returns
    'stdin' (Firefox gone -> exit) or 'sock' (reconnect)."""
    s.setblocking(False)
    sockbuf = b""
    while True:
        r, _, _ = select.select([sys.stdin, s], [], [])
        if sys.stdin in r:
            chunk = os.read(sys.stdin.fileno(), 1 << 16)
            if not chunk:
                return "stdin"
            inbox[0] += chunk
        # flush complete native messages (fresh + any buffered while
        # the socket was down) — controller deadline-checks stale ones
        while True:
            n, msg = read_native(inbox[0])
            if not n:
                break
            inbox[0] = inbox[0][n:]
            try:
                s.sendall(msg + b"\n")
            except OSError:
                return "sock"
        if s in r:
            chunk = s.recv(1 << 16)
            if not chunk:
                return "sock"
            sockbuf += chunk
            while b"\n" in sockbuf:
                line, sockbuf = sockbuf.split(b"\n", 1)
                if not line or len(line) > MAX_MSG:
                    continue
                out = struct.pack("<I", len(line)) + line
                os.write(sys.stdout.fileno(), out)


def main():
    if not SOCK:
        diag("missing STREAM_REMOTE_SOCK env; refusing to start")
        return 1
    os.set_blocking(sys.stdin.fileno(), False)
    inbox = [b""]
    # One process for the whole browser session: reconnect internally
    # on controller restarts/outages — no respawn churn.
    while True:
        s = connect_sock(inbox)
        marker = read_marker()
        if not marker:
            diag("connected but no session marker yet — retrying")
            s.close()
            import time
            time.sleep(RETRY_S)
            continue
        hello = {"v": 1, "marker": marker, "installation_id": INSTALL,
                 "display": os.environ.get("DISPLAY", "")}
        s.sendall(json.dumps(hello).encode() + b"\n")
        diag("connected to controller")
        ended = pump(s, inbox)
        s.close()
        if ended == "stdin":
            return 0
        diag("controller socket closed — reconnecting")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        diag("fatal:", e)
        sys.exit(1)
