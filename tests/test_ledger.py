import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "controller"))
from ledger import Ledger, ACTION_VER  # noqa: E402


class TestLedger(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.ledger = Ledger(self.path)

    def up(self, *a, **kw):
        """Write an interaction row at the CURRENT action version —
        unversioned rows simulate pre-versioning history and are only
        created explicitly."""
        kw.setdefault("ver", ACTION_VER)
        self.ledger.upsert_interaction(*a, **kw)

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

    def test_interaction_lifecycle(self):
        ix = "f" * 36
        # utterance stage
        self.up(
            ix, phrase="skip the ad", status="logged")
        # command stage: same id bumps attempts, fills route/op
        self.up(
            ix, route="cmd:skip_ad", op="skip_ad",
            request_id="a" * 36, attempt=True)
        # result stage
        self.up(
            ix, status="ok", code="skipped", message="Ad skipped.")
        rows = self.ledger.interactions_since(60)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["route"], "cmd:skip_ad")
        self.assertEqual(r["attempts"], 1)
        self.assertEqual(r["code"], "skipped")
        self.assertEqual(r["phrase"], "skip the ad")
        # correction marks the row
        self.assertTrue(self.ledger.set_feedback(ix, "wrong"))
        self.assertEqual(
            self.ledger.interactions_since(60)[0]["feedback"], "wrong")
        self.assertFalse(self.ledger.set_feedback("g" * 36, "wrong"))

    def test_match_route_recall(self):
        src = "a" * 36
        self.up(
            src, phrase="open youtube and play elias orkowski",
            route="task:router:youtube_play", op="elias orkowski",
            status="ok", code="task_done")
        # edge fillers drop out of the comparison
        hit = self.ledger.match_route(
            "please open youtube and play elias orkowski please")
        self.assertEqual(hit["kind"], "youtube_play")
        self.assertEqual(hit["q"], "elias orkowski")
        self.assertEqual(hit["src"], src)
        # exact phrase also recalls
        self.assertIsNotNone(
            self.ledger.match_route("open youtube and play elias orkowski"))
        # 'up' mid-phrase is content now ("play up" the movie != "play")
        # — the drift goes to the router rather than replaying args
        self.assertIsNone(self.ledger.match_route(
            "open up youtube and play elias orkowski"))

    def test_match_route_keeps_title_words_and_unicode(self):
        # "just dance" and "dance" are different requests; 猫 and 犬
        # are different requests — fillers only strip at the edges and
        # non-ASCII content words are preserved
        self.up(
            "a" * 36, phrase="on youtube play just dance",
            route="task:router:youtube_play", op="just dance",
            status="ok")
        self.assertIsNone(self.ledger.match_route("play dance on youtube"))
        self.assertIsNotNone(
            self.ledger.match_route("on youtube play just dance"))
        self.up(
            "b" * 36, phrase="play 猫 on youtube",
            route="task:router:youtube_play", op="猫", status="ok")
        # slot recall: the recipe is reused, the arg comes from the
        # NEW utterance — "play 犬" yields q="犬", never "猫"
        hit = self.ledger.match_route("play 犬 on youtube")
        self.assertEqual(hit["q"], "犬")
        self.assertIsNotNone(
            self.ledger.match_route("play 猫 on youtube"))

    def test_match_route_protects_query_slot(self):
        self.up(
            "a" * 36, phrase="play cats on youtube",
            route="task:grammar:youtube_play", op="cats", status="ok")
        # The frame is reused but the op is NEVER replayed verbatim —
        # the arg is extracted from THIS utterance's slot words.
        hit = self.ledger.match_route("play dogs on youtube")
        self.assertEqual(hit["q"], "dogs")
        hit = self.ledger.match_route("play the cats on youtube")
        self.assertEqual(hit["q"], "the cats")

    def test_match_route_arg_normalization_collisions(self):
        # The third review's table: normalization once let a near-miss
        # substitute the stored query verbatim.
        self.up(
            "a" * 36, phrase="on youtube play c++",
            route="task:router:youtube_play", op="c++", status="ok")
        hit = self.ledger.match_route("on youtube play c#")
        self.assertEqual(hit["q"], "c#")          # not the stored c++
        # 'thank you' used to all-filler-strip out of the slot —
        # now it locates, so a same-frame request recalls the recipe
        # and the arg comes from THIS utterance ("you" stays "you").
        self.up(
            "b" * 36, phrase="on youtube play thank you",
            route="task:router:youtube_play", op="thank you", status="ok")
        hit = self.ledger.match_route("on youtube play you")
        self.assertEqual(hit["q"], "you")
        # an exact (normalized) repeat still replays the stored recipe
        hit = self.ledger.match_route("on youtube play thank you")
        self.assertEqual(hit["q"], "thank you")
        # and 'someone like you' keeps its 'you' — the round-5 case
        hit = self.ledger.match_route("on youtube play someone like you")
        self.assertEqual(hit["q"], "someone like you")

    def test_match_route_bypasses_redacted_phrases(self):
        # Round-4: with LOG_UTTERANCES=0 the stored phrase is
        # 'Take me to [url]' — every URL request collides with it.
        # Redacted rows and redacted inputs are both opaque to recall.
        self.up(
            "a" * 36, phrase="take me to [url]",
            route="task:router:go_to", op="https://example.com",
            status="ok")
        self.assertIsNone(
            self.ledger.match_route("take me to https://example.org"))
        self.assertIsNone(
            self.ledger.match_route("take me to [url]"))

    def test_match_route_extracts_raw_arg_span(self):
        # 'Simon & Garfunkel': the '&' drops out of the token stream
        # but the extracted arg keeps the raw words of THIS utterance.
        self.up(
            "a" * 36, phrase="on youtube play hall and oates",
            route="task:router:youtube_play", op="hall and oates",
            status="ok")
        hit = self.ledger.match_route(
            "on youtube play simon & garfunkel")
        self.assertEqual(hit["q"], "simon & garfunkel")

    def test_match_route_media_play_recalls_service(self):
        self.up(
            "a" * 36, phrase="open bluey on disney plus",
            route="task:router:media_play", op="bluey",
            service="disney plus", status="ok")
        # verbatim repeat replays title AND the canonical service
        hit = self.ledger.match_route("open bluey on disney plus")
        self.assertEqual(hit["kind"], "media_play")
        self.assertEqual(hit["q"], "bluey")
        self.assertEqual(hit["service"], "disney plus")
        # same frame, new title — arg comes from this utterance
        hit = self.ledger.match_route("open arthur on disney plus")
        self.assertEqual(hit["q"], "arthur")
        self.assertEqual(hit["service"], "disney plus")
        # a different service is a different recipe — falls to router
        self.assertIsNone(
            self.ledger.match_route("open arthur on hulu"))

    def test_match_route_service_never_comes_from_the_title(self):
        # Round-5: 'Netflix vs the World on Hulu' — the title contains
        # a service name; scanning the phrase once picked the FIRST
        # service word and recalled netflix. The canonical column wins.
        self.up(
            "a" * 36, phrase="play netflix vs the world on hulu",
            route="task:router:media_play", op="netflix vs the world",
            service="hulu", status="ok")
        hit = self.ledger.match_route("play netflix vs the world on hulu")
        self.assertEqual(hit["service"], "hulu")
        # pre-service-column legacy rows cannot be verified -> skipped
        self.up(
            "b" * 36, phrase="open bluey on disney plus",
            route="task:router:media_play", op="bluey", status="ok")
        self.assertIsNone(
            self.ledger.match_route("open bluey on disney plus"))

    def test_match_route_media_search_stays_a_search(self):
        # Round-6: a stored 'search' must never come back as 'play'.
        self.up(
            "a" * 36, phrase="search for bluey on disney plus",
            route="task:grammar:media_search", op="bluey",
            service="disney plus", status="ok")
        # paraphrase recall preserves the ACTION kind
        hit = self.ledger.match_route(
            "could you search for bluey on disney plus")
        self.assertEqual(hit["kind"], "media_search")
        self.assertEqual(hit["q"], "bluey")
        self.assertEqual(hit["service"], "disney plus")
        # a play request can't borrow the search frame either
        self.assertIsNone(
            self.ledger.match_route("play bluey on disney plus"))

    def test_match_route_skips_unversioned_action_rows(self):
        # Round-7: rows written before the action-version column can't
        # establish search-vs-play -> they never recall, whatever
        # their wording. History is preserved; the first new request
        # just classifies fresh and writes a v1 row.
        self.ledger.upsert_interaction(
            "a" * 36, phrase="search for bluey on youtube",
            route="task:grammar:youtube_play", op="bluey", status="ok")
        self.ledger.upsert_interaction(
            "b" * 36, phrase="search for bluey on disney plus",
            route="task:grammar:media_play", op="bluey",
            service="disney plus", status="ok")
        self.ledger.upsert_interaction(
            "c" * 36, phrase="play bluey on disney plus",
            route="task:grammar:media_play", op="bluey",
            service="disney plus", status="ok")
        for phr in ("could you search for frozen on youtube",
                    "search for bluey on disney plus",
                    "play bluey on disney plus"):
            self.assertIsNone(self.ledger.match_route(phr), phr)
        # a versioned write recalls normally — search stays search
        self.up("d" * 36, phrase="search for bluey on disney plus",
                route="task:grammar:media_search", op="bluey",
                service="disney plus", status="ok")
        hit = self.ledger.match_route(
            "could you search for frozen on disney plus")
        self.assertEqual(hit["kind"], "media_search")
        self.assertEqual(hit["service"], "disney plus")

    def test_match_route_generic_recipe_cant_absorb_a_destination(self):
        # Round-8: stored 'search for the weather' + new 'could you
        # search for Frozen on YouTube' recalled a Google query for
        # 'Frozen on YouTube' plus a click instruction — the generic
        # frame matched and 'on youtube' landed in the extracted arg.
        # The destination belongs to a media_* kind; the hit drops.
        self.up(
            "a" * 36, phrase="search for the weather",
            route="task:router:search", op="the weather", status="ok")
        self.up(
            "b0" + "0" * 34, phrase="open quest diagnostics",
            route="task:router:open", op="quest diagnostics",
            status="ok")
        for phr in ("could you search for frozen on youtube",
                    "search for frozen on youtube",
                    "search for the weather on disney plus",
                    "open bluey on disney plus"):
            self.assertIsNone(self.ledger.match_route(phr), phr)
        # an ordinary web search still recalls — no destination named
        hit = self.ledger.match_route("search for cats")
        self.assertEqual(hit["kind"], "search")
        self.assertEqual(hit["q"], "cats")
        # and a media recipe is untouched — naming the destination IS
        # its argument contract; the generic row just can't win it
        self.up(
            "b" * 36, phrase="search for bluey on youtube",
            route="task:grammar:youtube_search", op="bluey",
            status="ok")
        hit = self.ledger.match_route("search for frozen on youtube")
        self.assertEqual(hit["kind"], "youtube_search")
        self.assertEqual(hit["q"], "frozen")

    def test_match_route_skips_mislabeled_generic_destination_rows(self):
        # A generic-kind row whose stored phrase names a service was
        # mislabeled at write time — verbatim repeats can't replay it.
        self.up(
            "a" * 36, phrase="open frozen on disney plus",
            route="task:router:open", op="frozen on disney plus",
            status="ok")
        self.up(
            "b" * 36, phrase="search for frozen on youtube",
            route="task:router:search", op="frozen on youtube",
            status="ok")
        self.assertIsNone(
            self.ledger.match_route("open frozen on disney plus"))
        # the same phrase under a media kind still recalls — and the
        # mislabeled row can never win ordering either
        self.up(
            "c" * 36, phrase="search for frozen on youtube",
            route="task:grammar:youtube_search", op="frozen",
            status="ok")
        hit = self.ledger.match_route("search for frozen on youtube")
        self.assertEqual(hit["kind"], "youtube_search")
        self.assertEqual(hit["src"], "c" * 36)

    def test_match_route_never_replays_episode_args(self):
        # The review's bug: Jaccard matched "season 1 episode 2" to a
        # stored "...episode 1" recipe at 0.875 and served episode 1.
        # Now: same frame + different slot words extracts the NEW arg.
        self.up(
            "a" * 36, phrase="play bluey season 1 episode 1 on youtube",
            route="task:grammar:youtube_play",
            op="bluey season 1 episode 1", status="ok")
        hit = self.ledger.match_route(
            "play bluey season 1 episode 2 on youtube")
        self.assertEqual(hit["q"], "bluey season 1 episode 2")
        self.assertIsNotNone(self.ledger.match_route(
            "play bluey season 1 episode 1 on youtube"))

    def test_match_route_preserves_word_order(self):
        # The follow-up review's case: "season 1 episode 2" and
        # "season 2 episode 1" share the same word MULTISET — only
        # ordered comparison separates them.
        self.up(
            "a" * 36, phrase="play bluey season 1 episode 2 on youtube",
            route="task:grammar:youtube_play",
            op="bluey season 1 episode 2", status="ok")
        self.assertIsNone(self.ledger.match_route(
            "on youtube play bluey season 2 episode 1"))
        # reordered same-meaning phrasing also misses — falls through
        # to the router, which parses the current args
        self.assertIsNone(self.ledger.match_route(
            "on youtube play bluey season 1 episode 2"))

    def test_match_route_rejects_negations(self):
        self.up(
            "a" * 36, phrase="play bluey on youtube",
            route="task:grammar:youtube_play", op="bluey", status="ok")
        for phr in ("do not play bluey on youtube",
                    "don't play bluey on youtube",
                    "could you not play bluey on youtube",
                    "never mind play bluey on youtube",
                    "cancel play bluey on youtube"):
            self.assertIsNone(self.ledger.match_route(phr), phr)
        # titles containing "not"/"dont"/"don't" are not negations
        self.up(
            "b" * 36, phrase="play not like us on youtube",
            route="task:grammar:youtube_play", op="not like us",
            status="ok")
        self.assertIsNotNone(
            self.ledger.match_route("play not like us on youtube"))
        hit = self.ledger.match_route(
            "play dont stop believin on youtube")
        self.assertEqual(hit["q"], "dont stop believin")
        hit = self.ledger.match_route(
            "play don't stop believin on youtube")
        self.assertEqual(hit["q"], "don't stop believin")
        # typed input with a curly apostrophe still negates
        self.assertIsNone(
            self.ledger.match_route("please don’t play bluey"))

    def test_negated_title_titles_and_commands(self):
        from ledger import negated
        for t, want in (
                ("please don’t pause", True),   # curly apostrophe
                ("play don't stop believin on youtube", False),
                ("i don't want that playing", True),
                ("could you not play bluey", True)):
            self.assertEqual(negated(t), want, t)

    def test_match_route_exclusions(self):
        def add(iid, **kw):
            self.up(iid, phrase="open reddit", **kw)
        add("a" * 36, route="task:router:go_to", op="reddit", status="ok")
        # pure-VLM rows carry no recipe
        add("b" * 36, route="task", status="ok")
        # failed routes never serve
        add("c" * 36, route="task:router:go_to", op="reddit", status="unknown")
        hit = self.ledger.match_route("open reddit")
        self.assertEqual(hit["src"], "a" * 36)
        # feedback='wrong' poisons the template
        self.ledger.set_feedback("a" * 36, "wrong")
        self.assertIsNone(self.ledger.match_route("open reddit"))

    def test_feedback_poisons_recall_source(self):
        self.up(
            "a" * 36, phrase="open reddit", route="task:router:go_to",
            op="reddit", status="ok")
        self.up(
            "b" * 36, phrase="open reddit", route="task:recall:go_to",
            op="reddit", status="ok", source="a" * 36)
        self.ledger.set_feedback("b" * 36, "wrong")
        rows = {r["interaction_id"]: r
                for r in self.ledger.interactions_since(60)}
        self.assertEqual(rows["a" * 36]["feedback"], "wrong")
        self.assertIsNone(self.ledger.match_route("open reddit"))

    def test_activity_buckets(self):
        self.ledger.bump_activity("command")
        self.ledger.bump_activity("command")
        self.ledger.bump_activity("task")
        self.ledger.bump_activity("utterance")
        self.ledger.bump_activity("nope")   # unknown kinds ignored
        buckets = self.ledger.activity_buckets()
        self.assertEqual(len(buckets), 1)
        self.assertEqual(buckets[0]["commands"], 2)
        self.assertEqual(buckets[0]["tasks"], 1)
        self.assertEqual(buckets[0]["utterances"], 1)


if __name__ == "__main__":
    unittest.main()
