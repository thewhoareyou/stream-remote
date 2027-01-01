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


@unittest.skipIf(app is None, "fastapi not importable here")
class TestPairing(unittest.TestCase):
    """Single-use invite -> redeem -> approve -> credential lifecycle:
    the phone redeems with nothing but the invite, approval happens
    loopback-only on the host, and the issued credential is a
    revocable per-device identity — the shared bearer keeps working."""

    class _Client:
        def __init__(self, host):
            self.host = host

    def setUp(self):
        # The test db file persists in tmpdir across RUNS — wipe the
        # pairing tables or a stale 'phone A' from a previous run wins
        # ORDER BY created lookups.
        for t in ("pair_invites", "devices"):
            app.ledger._conn.execute(f"DELETE FROM {t}")
        app.ledger._conn.commit()

    def _req(self, body=None, loopback=True, token=""):
        r = Req(body or {})
        r.headers = ({"authorization": f"Bearer {token}"}
                     if token else {})
        r.client = self._Client("127.0.0.1" if loopback else "10.0.0.5")
        return r

    def _invite(self):
        res = asyncio.run(app.pair_invite(self._req(
            {"endpoint": "https://10.0.0.2:8787",
             "fingerprint": "AA:BB:CC", "label": "testhost"})))
        return res["invite"], res["uri"]

    def test_invite_loopback_only(self):
        res = asyncio.run(app.pair_invite(self._req(loopback=False)))
        self.assertEqual(res.status_code, 403)

    def test_invite_uri_carries_endpoint_invite_fingerprint(self):
        invite, uri = self._invite()
        self.assertTrue(uri.startswith("sr://pair?"))
        self.assertIn("e=https%3A%2F%2F10.0.0.2%3A8787", uri)
        self.assertIn(f"i={invite}", uri)
        self.assertIn("f=AABBCC", uri)          # hex normalized
        self.assertIn("l=testhost", uri)

    def test_redeem_unknown_invite(self):
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": "nope", "device": "phone"})))
        self.assertEqual(res.status_code, 410)
        self.assertEqual(json.loads(res.body)["code"], "unknown_invite")

    def test_full_lifecycle_redeem_approve_credential(self):
        invite, _ = self._invite()
        # phone redeems -> pending, and the device label shows up on
        # the host's pending list
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "pixel 8"})))
        self.assertEqual(res["code"], "pending")
        pend = asyncio.run(app.pair_pending(self._req()))["pending"]
        # other tests leak pending rows into the shared db — find THIS one
        self.assertTrue(any(p["invite_id"] == invite and
                            p["device"] == "pixel 8" for p in pend))
        # polling again is still pending — no credential leaks early
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "pixel 8"})))
        self.assertEqual(res["code"], "pending")
        # host approves -> next redeem returns the credential once
        res = asyncio.run(app.pair_approve(self._req(
            {"invite": invite, "label": "pixel 8"})))
        self.assertEqual(res["status"], "ok")
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "pixel 8"})))
        self.assertEqual(res["code"], "approved")
        token = res["token"]
        self.assertTrue(token)
        # the invite is spent — a replay gets nothing
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "pixel 8"})))
        self.assertEqual(res.status_code, 410)
        self.assertEqual(json.loads(res.body)["code"], "invite_consumed")
        # ...and the credential itself authenticates as the device
        ident = asyncio.run(app.auth(self._req(token=token)))
        self.assertEqual(ident, "pixel 8")

    def test_approve_only_pending(self):
        invite, _ = self._invite()  # open, not redeemed yet
        res = asyncio.run(app.pair_approve(self._req(
            {"invite": invite})))
        self.assertEqual(res.status_code, 410)

    def test_cancel_kills_open_invite(self):
        invite, _ = self._invite()
        asyncio.run(app.pair_cancel(self._req({"invite": invite})))
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "x"})))
        self.assertEqual(res.status_code, 410)
        self.assertEqual(json.loads(res.body)["code"],
                         "invite_cancelled")

    def test_expired_invite_rejects(self):
        invite, _ = self._invite()
        app.ledger._conn.execute(
            "UPDATE pair_invites SET expires=? WHERE invite_id=?",
            (time.time() - 1, invite))
        app.ledger._conn.commit()
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "x"})))
        self.assertEqual(res.status_code, 410)
        self.assertEqual(json.loads(res.body)["code"],
                         "invite_expired")

    def test_approve_after_deadline_is_refused(self):
        invite, _ = self._invite()
        asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "x"})))
        app.ledger._conn.execute(
            "UPDATE pair_invites SET expires=? WHERE invite_id=?",
            (time.time() - 1, invite))
        app.ledger._conn.commit()
        res = asyncio.run(app.pair_approve(self._req(
            {"invite": invite, "label": "x"})))
        self.assertEqual(res.status_code, 410)
        # and the invite is terminally expired — no zombie approval
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "x"})))
        self.assertEqual(res.status_code, 410)

    def test_collect_after_deadline_is_refused(self):
        invite, _ = self._invite()
        asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "x"})))
        asyncio.run(app.pair_approve(self._req(
            {"invite": invite, "label": "x"})))
        app.ledger._conn.execute(
            "UPDATE pair_invites SET expires=? WHERE invite_id=?",
            (time.time() - 1, invite))
        app.ledger._conn.commit()
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "x"})))
        self.assertEqual(res.status_code, 410)
        # the staged raw credential was cleared with the expiry —
        # nothing reusable sits in the row
        cred = app.ledger._conn.execute(
            "SELECT credential FROM pair_invites WHERE invite_id=?",
            (invite,)).fetchone()[0]
        self.assertIsNone(cred)

    def test_second_device_cannot_claim_a_pending_invite(self):
        invite, _ = self._invite()
        asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "phone A"})))
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "phone B"})))
        self.assertEqual(res.status_code, 409)
        # approval binds to A's claim; B can't collect the credential
        asyncio.run(app.pair_approve(self._req(
            {"invite": invite, "label": "phone A"})))
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "phone B"})))
        self.assertEqual(res.status_code, 409)
        res = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "phone A"})))
        self.assertEqual(res["code"], "approved")

    def test_sweep_retires_expired_invites_and_stale_devices(self):
        invite, _ = self._invite()
        asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "x"})))
        asyncio.run(app.pair_approve(self._req(
            {"invite": invite, "label": "x"})))
        app.ledger._conn.execute(
            "UPDATE pair_invites SET expires=? WHERE invite_id=?",
            (time.time() - 1, invite))
        app.ledger._conn.commit()
        out = app.ledger.sweep_pairing()
        self.assertEqual(out["expired_invites"], 1)
        row = app.ledger._conn.execute(
            "SELECT state, credential FROM pair_invites WHERE invite_id=?",
            (invite,)).fetchone()
        self.assertEqual(row[0], "expired")
        self.assertIsNone(row[1])

    def test_revoke_device_blocks_only_it(self):
        invite, _ = self._invite()
        asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "phone A"})))
        asyncio.run(app.pair_approve(self._req(
            {"invite": invite, "label": "phone A"})))
        token_a = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "phone A"})))["token"]
        # second phone pairs independently
        invite2, _ = self._invite()
        asyncio.run(app.pair_redeem(self._req(
            {"invite": invite2, "device": "phone B"})))
        asyncio.run(app.pair_approve(self._req(
            {"invite": invite2, "label": "phone B"})))
        token_b = asyncio.run(app.pair_redeem(self._req(
            {"invite": invite2, "device": "phone B"})))["token"]
        # revoke A via its own credential — B and the bearer still auth
        devs = asyncio.run(app.devices(
            self._req(), login="tester"))["devices"]
        a_id = next(d["device_id"] for d in devs
                    if d["label"] == "phone A")
        asyncio.run(app.device_revoke(
            self._req({"device_id": a_id}), login="tester"))
        self.assertIsNone(asyncio.run(app.auth(self._req(token=token_a))))
        self.assertEqual(asyncio.run(app.auth(
            self._req(token=token_b))), "phone B")
        # an unknown token is still nobody
        self.assertIsNone(asyncio.run(app.auth(
            self._req(token="not-any-token"))))

    def test_approve_and_pending_are_loopback_only(self):
        invite, _ = self._invite()
        asyncio.run(app.pair_redeem(self._req(
            {"invite": invite, "device": "x"})))
        res = asyncio.run(app.pair_pending(self._req(loopback=False)))
        self.assertEqual(res.status_code, 403)
        res = asyncio.run(app.pair_approve(self._req(
            {"invite": invite}, loopback=False)))
        self.assertEqual(res.status_code, 403)

    def test_loopback_does_not_cover_proxied_requests(self):
        # Behind tailscale serve every request arrives from 127.0.0.1 —
        # the injected identity header is how a proxied caller is told
        # apart from a local process.
        invite, _ = self._invite()
        r = self._req({"invite": invite})
        r.headers["tailscale-user-login"] = "someone@tailnet"
        r.client = self._Client("127.0.0.1")
        res = asyncio.run(app.pair_approve(r))
        self.assertEqual(res.status_code, 403)


@unittest.skipIf(app is None, "fastapi not importable here")
class TestFavorites(unittest.TestCase):
    """Host-side favorites: add via a device/bearer credential, list +
    delete work loopback (the desktop UI) or authed (the phone)."""

    def _req(self, body=None, loopback=True, token=""):
        r = Req(body or {})
        r.headers = ({"authorization": f"Bearer {token}"}
                     if token else {})
        r.client = TestPairing._Client(
            "127.0.0.1" if loopback else "10.0.0.5")
        return r

    def test_add_list_delete_roundtrip(self):
        res = asyncio.run(app.favorite_add(self._req(
            {"label": "Bluey", "op": "watch", "title": "bluey"},
            token="tok"), login="tester"))
        self.assertEqual(res["status"], "ok")
        fav_id = res["fav_id"]
        favs = asyncio.run(app.favorites(self._req(), login=None))[
            "favorites"]
        row = next(f for f in favs if f["fav_id"] == fav_id)
        self.assertEqual(row["label"], "Bluey")
        self.assertEqual(row["op"], "watch")
        res = asyncio.run(app.favorite_remove(fav_id, self._req(),
                                              login=None))
        self.assertEqual(res["status"], "ok")
        favs = asyncio.run(app.favorites(self._req(), login=None))[
            "favorites"]
        self.assertFalse(any(f["fav_id"] == fav_id for f in favs))

    def test_add_needs_label_and_content(self):
        res = asyncio.run(app.favorite_add(self._req(
            {"label": "X"}, token="t"), login="tester"))
        self.assertEqual(res.status_code, 422)
        res = asyncio.run(app.favorite_add(self._req(
            {"op": "pause"}, token="t"), login="tester"))
        self.assertEqual(res.status_code, 422)

    def test_add_requires_auth(self):
        res = asyncio.run(app.favorite_add(self._req(
            {"label": "X", "op": "pause"}), login=None))
        self.assertEqual(res.status_code, 401)

    def test_state_reachable_loopback_without_token(self):
        res = asyncio.run(app.state(self._req(), login=None))
        self.assertEqual(res["status"], "ok")
        res = asyncio.run(app.state(self._req(loopback=False), login=None))
        self.assertEqual(res.status_code, 401)


if __name__ == "__main__":
    unittest.main()
