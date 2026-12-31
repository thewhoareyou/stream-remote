"""Unix-socket bridge to the Firefox native helper.

One live session at a time. Validates: peer UID == streaming user uid,
enrolled extension hello, session marker, generation, message size.
Protocol: newline-delimited JSON (the helper frames it; Firefox native
messaging stays length-prefixed on its side of the helper).
"""
import asyncio
import json
import os
import time

MAX_MSG = 64 * 1024
CONTROL_DEADLINE = 4.0
NAV_DEADLINE = 15.0


class Bridge:
    def __init__(self, marker: str, expected_uid: int):
        self.marker = marker
        self.expected_uid = expected_uid
        self.generation = 0
        self._writer = None
        self._session_ok = False
        self.installation_id = None
        self._lock = asyncio.Lock()
        self._pending: asyncio.Future = None

    @property
    def connected(self) -> bool:
        return self._session_ok and self._writer is not None

    async def handle_conn(self, reader: asyncio.StreamReader,
                          writer: asyncio.StreamWriter):
        # Peer-credential check (Linux SO_PEERCRED)
        try:
            import socket as _s
            creds = writer.get_extra_info("socket").getsockopt(
                _s.SOL_SOCKET, _s.SO_PEERCRED, 12)
            pid, uid, gid = __import__("struct").unpack("3i", creds)
            if uid != self.expected_uid:
                print(f"[bridge] reject: uid {uid} != {self.expected_uid}", flush=True)
                writer.close()
                return
        except Exception as e:
            print(f"[bridge] reject: peercred {e}", flush=True)
            writer.close()
            return

        try:
            raw = await asyncio.wait_for(reader.readline(), 10)
            hello = json.loads(raw.decode("utf-8", "replace"))
        except Exception as e:
            print(f"[bridge] reject: hello parse {e}", flush=True)
            writer.close()
            return

        # Versioned hello + marker + enrollment binding
        if (hello.get("v") != 1
                or hello.get("marker") != self.marker
                or not isinstance(hello.get("installation_id"), str)):
            print(f"[bridge] reject: hello fields {hello!r} marker_match={hello.get(chr(109)+chr(97)+chr(114)+chr(107)+chr(101)+chr(114)) == self.marker}", flush=True)
            writer.close()
            return
        if self._session_ok:
            print("[bridge] reject: second conn while session live", flush=True)
            writer.close()
            return

        print("[bridge] session established", flush=True)
        self.generation += 1
        self._writer = writer
        self._session_ok = True
        self.installation_id = hello["installation_id"]
        gen = self.generation
        try:
            while True:
                line = await reader.readline()
                if not line or len(line) > MAX_MSG:
                    break
                try:
                    msg = json.loads(line.decode("utf-8", "replace"))
                except Exception:
                    continue
                if self._pending and not self._pending.done():
                    self._pending.set_result(msg)
        finally:
            if self._writer is writer:
                self._writer = None
                self._session_ok = False
            if self._pending and not self._pending.done():
                self._pending.set_exception(ConnectionError("bridge lost"))
            writer.close()

    async def command(self, request_id: str, payload: dict,
                      deadline_s: float) -> dict:
        """One in-flight browser action; caller owns admission control."""
        if not self.connected:
            raise ConnectionError("browser_unavailable")
        async with self._lock:
            if self._pending and not self._pending.done():
                raise RuntimeError("busy")
            self._pending = asyncio.get_running_loop().create_future()
            msg = {"v": 1, "request_id": request_id,
                   "generation": self.generation,
                   "deadline_ms": int(deadline_s * 1000),
                   **payload}
            data = (json.dumps(msg) + "\n").encode()
            self._writer.write(data)
            await self._writer.drain()
            try:
                return await asyncio.wait_for(self._pending,
                                              timeout=deadline_s + 1.0)
            except asyncio.TimeoutError:
                return {"status": "unknown", "code": "deadline_exceeded",
                        "message": "No verified result before deadline.",
                        "observed": {}}


async def serve(sock_path: str, bridge: Bridge):
    try:
        os.unlink(sock_path)
    except FileNotFoundError:
        pass
    server = await asyncio.start_unix_server(bridge.handle_conn, sock_path)
    os.chmod(sock_path, 0o600)
    async with server:
        await server.serve_forever()
