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
import socket
import struct
import sys

SOCK = os.environ.get("STREAM_REMOTE_SOCK")
MARKER = os.environ.get("STREAM_REMOTE_SESSION")
INSTALL = os.environ.get("STREAM_REMOTE_INSTALL", "")
MAX_MSG = 64 * 1024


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


def main():
    if not SOCK:
        diag("missing STREAM_REMOTE_SOCK env; refusing to start")
        return 1
    # Prefer the live session file over the launch-time env: the controller
    # regenerates the marker per desktop session, and firefox respawns this
    # helper on every reconnect - reading the file lets us re-auth after a
    # controller restart without a browser restart.
    marker = MARKER
    marker_file = os.path.join(os.path.dirname(SOCK), "session")
    try:
        with open(marker_file) as f:
            marker = f.read().strip()
    except OSError:
        pass
    if not marker:
        diag("no session marker (file or env); refusing to start")
        return 1
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(SOCK)

    hello = {"v": 1, "marker": marker, "installation_id": INSTALL,
             "display": os.environ.get("DISPLAY", "")}
    s.sendall(json.dumps(hello).encode() + b"\n")

    s.setblocking(False)
    os.set_blocking(sys.stdin.fileno(), False)

    inbuf = b""
    sockbuf = b""
    import select
    while True:
        r, _, _ = select.select([sys.stdin, s], [], [])
        if sys.stdin in r:
            chunk = os.read(sys.stdin.fileno(), 1 << 16)
            if not chunk:
                return 0  # firefox closed stdin -> exit
            inbuf += chunk
            while True:
                n, msg = read_native(inbuf)
                if not n:
                    break
                inbuf = inbuf[n:]
                s.sendall(msg + b"\n")
        if s in r:
            chunk = s.recv(1 << 16)
            if not chunk:
                diag("controller socket closed")
                return 0
            sockbuf += chunk
            while b"\n" in sockbuf:
                line, sockbuf = sockbuf.split(b"\n", 1)
                if not line:
                    continue
                if len(line) > MAX_MSG:
                    continue
                out = struct.pack("<I", len(line)) + line
                os.write(sys.stdout.fileno(), out)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        diag("fatal:", e)
        sys.exit(1)
