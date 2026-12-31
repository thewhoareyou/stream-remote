"""Bridge reply-matching: replies are bound to request_id — a stale or
foreign reply must not resolve the in-flight command."""
import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "controller"))
from bridge import Bridge  # noqa: E402


class TestBridgeMatching(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.sock = os.path.join(self.dir, "bridge.sock")

    def _run(self, coro):
        return asyncio.run(coro)

    async def _session(self, bridge):
        server = await asyncio.start_unix_server(
            bridge.handle_conn, self.sock)
        reader, writer = await asyncio.open_unix_connection(self.sock)
        writer.write((json.dumps({
            "v": 1, "marker": "m", "installation_id": "inst-1",
            "display": ""}) + "\n").encode())
        await writer.drain()
        await asyncio.sleep(0.05)
        self.assertTrue(bridge.connected)
        return server, reader, writer

    def test_matching_reply_resolves(self):
        async def go():
            bridge = Bridge("m", os.getuid())
            server, reader, writer = await self._session(bridge)
            task = asyncio.create_task(
                bridge.command("req-A", {"op": "pause"}, 2.0))
            await asyncio.sleep(0.05)
            req = json.loads((await reader.readline()).decode())
            self.assertEqual(req["request_id"], "req-A")
            writer.write((json.dumps({
                "request_id": "req-A", "status": "ok",
                "code": "paused", "message": "Paused.",
                "observed": {}}) + "\n").encode())
            await writer.drain()
            res = await asyncio.wait_for(task, 3)
            self.assertEqual(res["code"], "paused")
            server.close()
            writer.close()

        self._run(go())

    def test_stale_reply_does_not_resolve(self):
        async def go():
            bridge = Bridge("m", os.getuid())
            server, reader, writer = await self._session(bridge)
            task = asyncio.create_task(
                bridge.command("req-B", {"op": "resume"}, 2.0))
            await asyncio.sleep(0.05)
            await reader.readline()  # consume the outbound request
            # A reply for a DIFFERENT request id must be dropped…
            writer.write((json.dumps({
                "request_id": "req-OLD", "status": "ok",
                "code": "bogus", "message": "stale",
                "observed": {}}) + "\n").encode())
            await writer.drain()
            await asyncio.sleep(0.05)
            self.assertFalse(task.done())
            # …and the real reply still resolves.
            writer.write((json.dumps({
                "request_id": "req-B", "status": "ok",
                "code": "playing", "message": "Resumed.",
                "observed": {}}) + "\n").encode())
            await writer.drain()
            res = await asyncio.wait_for(task, 3)
            self.assertEqual(res["code"], "playing")
            server.close()
            writer.close()

        self._run(go())

    def test_wrong_marker_rejected(self):
        async def go():
            bridge = Bridge("m", os.getuid())
            server = await asyncio.start_unix_server(
                bridge.handle_conn, self.sock)
            reader, writer = await asyncio.open_unix_connection(self.sock)
            writer.write((json.dumps({
                "v": 1, "marker": "WRONG",
                "installation_id": "inst-1", "display": ""}) + "\n")
                .encode())
            await writer.drain()
            await asyncio.sleep(0.05)
            self.assertFalse(bridge.connected)
            server.close()
            writer.close()

        self._run(go())


if __name__ == "__main__":
    unittest.main()
