"""Regression: /v1/task must not 500 on the negation check, a plain
request, or the completion write. The d938fb3 build called
ledger.negated() on a Ledger INSTANCE — the function lives at module
scope — so every task returned HTTP 500 ("Remote offline" on the
phone) with tests green. The same shape returned at the completion
write as ver=ledger.ACTION_VER: worker ran, then 500, with the retry
repeating a completed action. Exercise the handler directly, armed,
with a real interaction ID and a stub worker."""
import asyncio
import itertools
import json
import os
import sys
import tempfile
import time
import unittest

os.environ["STREAM_REMOTE_PERSONALITY"] = "agent"  # no bridge host here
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


# A stand-in for agent/agent.py: prints one JSON result line. Text
# containing "failworker" yields an unsuccessful reply.
STUB_AGENT = """import json, sys
t = sys.argv[1] if len(sys.argv) > 1 else ''
if 'failworker' in t:
    print(json.dumps({'status': 'fail', 'code': 'not_found',
                      'message': 'no dice'}))
else:
    print(json.dumps({'status': 'ok', 'code': 'done',
                      'message': 'did it',
                      'resolved': {'via': 'grammar',
                                   'intent': {'kind': 'search',
                                              'q': 'bluey'}}}))
"""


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


@unittest.skipIf(app is None, "fastapi not importable here")
class TestTaskCompletionWrite(unittest.TestCase):
    """An armed task with a real interaction ID runs the worker and
    records the outcome. The ver= write once raised AttributeError ->
    HTTP 500 *after* the action completed — and 'Remote offline' on the
    phone invited a retry that repeats it."""

    def setUp(self):
        app._armed_until = time.time() + 60
        self._saved_agent = os.environ.get("STREAM_REMOTE_AGENT")
        self._saved_recall = app.ROUTE_RECALL
        fd, self._stub = tempfile.mkstemp(suffix=".py")
        with os.fdopen(fd, "w") as f:
            f.write(STUB_AGENT)
        os.environ["STREAM_REMOTE_AGENT"] = self._stub

    def tearDown(self):
        app._armed_until = 0.0
        app.ROUTE_RECALL = self._saved_recall
        if self._saved_agent is None:
            os.environ.pop("STREAM_REMOTE_AGENT", None)
        else:
            os.environ["STREAM_REMOTE_AGENT"] = self._saved_agent
        os.unlink(self._stub)

    _COUNTER = itertools.count()

    def _task(self, text, interaction=True):
        # A fresh UUID per CALL (not per test) — the rows persist in
        # the shared test db and upsert merges on collision.
        self.last_id = (f"123e4567-e89b-12d3-a456-"
                        f"{int(time.time()*1000) % 10**8:08d}"
                        f"{next(self._COUNTER) % 10000:04d}")
        body = {"text": text}
        if interaction:
            body["interaction"] = self.last_id
        return asyncio.run(app.task(Req(body), login="tester"))

    def _row(self, interaction):
        return app.ledger._conn.execute(
            "SELECT status, code, route, op, ver FROM interactions"
            " WHERE interaction_id=?", (interaction,)).fetchone()

    def test_ok_worker_writes_versioned_row_and_returns_200(self):
        res = self._task("search for bluey")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(json.loads(res.body)["status"], "ok")
        row = self._row(self.last_id)
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "ok")
        self.assertEqual(row[2], "task:grammar:search")
        self.assertEqual(row[4], app.ACTION_VER)

    def test_fail_worker_still_records_and_returns_200(self):
        res = self._task("failworker thing")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(json.loads(res.body)["status"], "fail")
        row = self._row(self.last_id)
        self.assertEqual(row[0], "fail")
        self.assertEqual(row[4], app.ACTION_VER)

    def test_recall_disabled_same_path(self):
        app.ROUTE_RECALL = False
        res = self._task("search for bluey")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(json.loads(res.body)["status"], "ok")
        self.assertIsNotNone(self._row(self.last_id))

    def test_no_interaction_id_still_200(self):
        res = self._task("search for bluey", interaction=False)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(json.loads(res.body)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
