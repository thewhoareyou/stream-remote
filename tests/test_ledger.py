import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "controller"))
from ledger import Ledger  # noqa: E402


class TestLedger(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.ledger = Ledger(self.path)

    def test_reserve_new_duplicate_conflict(self):
        body = {"id": "a" * 36, "op": "pause", "sent_at": "2026-01-01T00:00:00Z"}
        self.assertEqual(self.ledger.reserve(body["id"], body), "new")
        # same id + same body -> duplicate (replay-safe)
        self.assertEqual(self.ledger.reserve(body["id"], body), "duplicate")
        # same id + different body -> conflict
        other = dict(body, op="resume")
        self.assertEqual(self.ledger.reserve(body["id"], other), "conflict")
        # different id -> new
        b2 = dict(body, id="b" * 36)
        self.assertEqual(self.ledger.reserve(b2["id"], b2), "new")

    def test_finish_and_lookup(self):
        rid = "c" * 36
        body = {"id": rid, "op": "watch", "title": "bluey",
                "sent_at": "2026-01-01T00:00:00Z"}
        self.ledger.reserve(rid, body)
        self.ledger.finish(rid, "ok", "playing", "Bluey is playing.",
                           {"player": "playing"})
        row = self.ledger.lookup(rid)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["code"], "playing")
        self.assertEqual(row["observed"]["player"], "playing")

    def test_lookup_unknown(self):
        self.assertIsNone(self.ledger.lookup("d" * 36))

    def test_prune(self):
        rid = "e" * 36
        self.ledger.reserve(rid, {"id": rid, "op": "pause",
                                  "sent_at": "2026-01-01T00:00:00Z"})
        self.ledger._conn.execute("UPDATE requests SET created=?",
                                  (time.time() - 90000,))
        self.ledger._conn.commit()
        self.ledger.prune()
        self.assertIsNone(self.ledger.lookup(rid))


if __name__ == "__main__":
    unittest.main()
