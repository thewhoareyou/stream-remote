"""Schema-level tests for the command validator (spec §6 request schema)."""
import os
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone

# app.py reads config from env at import time — set harmless values first
os.environ.setdefault("STREAM_REMOTE_SOCK",
                      os.path.join(tempfile.gettempdir(), "sr-test.sock"))
os.environ.setdefault("STREAM_REMOTE_SESSION", "test-session-marker")
os.environ.setdefault("STREAM_REMOTE_TOKEN_HASH", "x" * 64)
os.environ.setdefault("STREAM_REMOTE_LEDGER",
                      os.path.join(tempfile.gettempdir(), "sr-test.db"))

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "controller"))

import unittest


def fresh(**kw):
    body = {"id": str(uuid.uuid4()),
            "sent_at": datetime.now(timezone.utc).isoformat(),
            "op": "pause"}
    body.update(kw)
    return body


class TestValidate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import app as _app  # noqa
            cls.v = staticmethod(_app._validate)
        except ImportError:
            raise unittest.SkipTest("fastapi not importable here")

    def test_ok_pause(self):
        self.assertIsNone(self.v(fresh()))

    def test_ok_watch(self):
        self.assertIsNone(self.v(fresh(op="watch", title="bluey")))

    def test_unknown_field(self):
        self.assertIsNotNone(self.v(fresh(evil=1)))

    def test_watch_needs_title(self):
        self.assertIsNotNone(self.v(fresh(op="watch")))

    def test_watch_rejects_bad_title(self):
        self.assertIsNotNone(self.v(fresh(op="watch", title="netflix")))

    def test_pause_rejects_args(self):
        self.assertIsNotNone(self.v(fresh(title="bluey")))

    def test_seek_enum(self):
        self.assertIsNone(self.v(fresh(op="seek", seconds=-10)))
        self.assertIsNotNone(self.v(fresh(op="seek", seconds=-15)))

    def test_stale(self):
        old = datetime.fromtimestamp(time.time() - 60, timezone.utc)
        self.assertIsNotNone(self.v(fresh(sent_at=old.isoformat())))

    def test_bad_uuid(self):
        self.assertIsNotNone(self.v(fresh(id="not-a-uuid")))


if __name__ == "__main__":
    unittest.main()
