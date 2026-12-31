"""Regression: /v1/task must not 500 on the negation check or a plain
request. The d938fb3 build called ledger.negated() on a Ledger
INSTANCE — the function lives at module scope — so every task
returned HTTP 500 ("Remote offline" on the phone) with tests green.
Exercise the handler directly."""
import asyncio
import os
import sys
import tempfile
import unittest

os.environ.setdefault("STREAM_REMOTE_SOCK",
                      os.path.join(tempfile.gettempdir(), "sr-test-task.sock"))
os.environ.setdefault("STREAM_REMOTE_SESSION", "test-session-marker")
os.environ.setdefault("STREAM_REMOTE_TOKEN_HASH", "x" * 64)
os.environ.setdefault("STREAM_REMOTE_LEDGER",
                      os.path.join(tempfile.gettempdir(), "sr-test-task.db"))

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "controller"))

try:
    import app  # noqa: E402
except ModuleNotFoundError:
    app = None


class Req:
    def __init__(self, body):
        self._body = body
        self.query_params = {}

    async def json(self):
        return self._body


@unittest.skipIf(app is None, "fastapi not importable here")
class TestTaskEndpoint(unittest.TestCase):
    def _post(self, body):
        return asyncio.run(app.task(Req(body), login="tester"))

    def test_negated_request_ignored_no_worker(self):
        res = self._post({"text": "could you not play bluey"})
        self.assertEqual(res["code"], "ignored")

    def test_title_with_negation_words_is_not_dropped(self):
        # reaches the arm check (disarmed in tests) instead of being
        # ignored or crashing — proves the guard didn't fire and the
        # handler itself is reachable
        res = self._post({"text": "play don't stop believin on youtube"})
        self.assertEqual(res.status_code, 423)

    def test_plain_request_passes_negation_gate(self):
        res = self._post({"text": "open youtube"})
        self.assertEqual(res.status_code, 423)  # disarmed, not 500


if __name__ == "__main__":
    unittest.main()
