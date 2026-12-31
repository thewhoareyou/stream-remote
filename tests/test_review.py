import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "controller"))
import review  # noqa: E402


class TestQuietSlot(unittest.TestCase):
    @staticmethod
    def _ts_at(hour):
        lt = time.localtime()
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour,
                            0, 0, 0, 0, -1))

    def test_least_used_hour_in_window(self):
        # Buckets at LOCAL hours 2/3/4am: heavy at 2, quiet 3, some 4.
        buckets = [
            {"bucket": self._ts_at(2), "commands": 50, "tasks": 10,
             "utterances": 0},
            {"bucket": self._ts_at(3), "commands": 0, "tasks": 0,
             "utterances": 0},
            {"bucket": self._ts_at(4), "commands": 5, "tasks": 0,
             "utterances": 0},
        ]
        self.assertEqual(review.quiet_slot_hour(buckets), 3)

    def test_empty_history_uses_window_start(self):
        self.assertEqual(review.quiet_slot_hour([]), 2)

    def test_playback_counts_toward_hour_use(self):
        # An hour of watching with no commands is still an hour in use —
        # playback observations keep the reviewer out of viewing time.
        buckets = [
            {"bucket": self._ts_at(2), "commands": 0, "tasks": 0,
             "utterances": 0, "playback": 30},
            {"bucket": self._ts_at(3), "commands": 2, "tasks": 0,
             "utterances": 0, "playback": 0},
            {"bucket": self._ts_at(4), "commands": 0, "tasks": 0,
             "utterances": 0, "playback": 0},
        ]
        self.assertEqual(review.quiet_slot_hour(buckets), 4)


class TestGrouping(unittest.TestCase):
    def test_episode_groups_immediate_repeats(self):
        t = time.time()
        rows = [
            {"interaction_id": "i1", "phrase": "skip the ad",
             "route": "task", "op": None, "status": "ok",
             "code": "task_done", "message": "x", "attempts": 1,
             "feedback": None, "created": t - 100},
            {"interaction_id": "i2", "phrase": "skip the ad",
             "route": "task", "op": None, "status": "ok",
             "code": "task_done", "message": "x", "attempts": 1,
             "feedback": "wrong", "created": t - 90},
            {"interaction_id": "i3", "phrase": "skip the ad",
             "route": "task", "op": None, "status": "ok",
             "code": "task_done", "message": "x", "attempts": 1,
             "feedback": None, "created": t},  # >10min later? no — same ep
        ]
        eps = review.group_interactions(rows)
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["episode_size"], 3)
        self.assertEqual(eps[0]["user_corrections"], 1)

    def test_episode_splits_after_gap(self):
        t = time.time()
        rows = [
            {"interaction_id": "i1", "phrase": "pause", "route": "cmd:pause",
             "op": "pause", "status": "ok", "code": "paused", "message": "",
             "attempts": 1, "feedback": None, "created": t - 2000},
            {"interaction_id": "i2", "phrase": "pause", "route": "cmd:pause",
             "op": "pause", "status": "ok", "code": "paused", "message": "",
             "attempts": 1, "feedback": None, "created": t},
        ]
        self.assertEqual(len(review.group_interactions(rows)), 2)

    def test_cluster_merges_paraphrases_across_routes(self):
        t = time.time()
        rows = [
            {"interaction_id": "i1", "phrase": "skip the ad",
             "route": "cmd:skip_ad", "op": "skip_ad", "status": "ok",
             "code": "skipped", "message": "", "attempts": 1,
             "feedback": None, "created": t - 100},
            # same goal via a different route — one episode
            {"interaction_id": "i2", "phrase": "get rid of this commercial",
             "route": "task", "op": None, "status": "unknown",
             "code": "stuck", "message": "", "attempts": 1,
             "feedback": "wrong", "created": t},
            # unrelated goal stays separate
            {"interaction_id": "i3", "phrase": "pause",
             "route": "cmd:pause", "op": "pause", "status": "ok",
             "code": "paused", "message": "", "attempts": 1,
             "feedback": None, "created": t},
        ]
        pk = {"skip the ad": "c0", "get rid of this commercial": "c0"}
        eps = review.group_interactions(rows, pk)
        self.assertEqual(len(eps), 2)
        merged = next(e for e in eps if e["episode_size"] == 2)
        self.assertEqual(set(merged["phrasings"]),
                         {"skip the ad", "get rid of this commercial"})
        self.assertEqual(merged["user_corrections"], 1)
        self.assertIn("cmd:skip_ad", merged["routes"])
        # no phrase_key -> literal grouping, unchanged behavior
        self.assertEqual(len(review.group_interactions(rows)), 3)


class TestClustering(unittest.TestCase):
    def test_cluster_phrases_single_linkage(self):
        items = [("a", frozenset()), ("b", frozenset()),
                 ("c", frozenset()), ("d", frozenset())]
        vectors = [[1, 0], [0.99, 0.1], [0.98, 0.11], [0, 1]]
        out = review.cluster_phrases(items, vectors, threshold=0.9)
        self.assertEqual(out["a"], out["b"])
        self.assertEqual(out["b"], out["c"])  # chained merge
        self.assertNotEqual(out["a"], out["d"])

    def test_op_conflict_blocks_merge(self):
        # 'play cats' vs 'play dogs' embed nearly identical — the slot
        # guard, not the model, keeps them in separate episodes.
        items = [("play cats", {"cats"}), ("play dogs", {"dogs"}),
                 ("play the cats", {"cats"}), ("skip the ad", set())]
        identical = [1.0, 0.0]
        out = review.cluster_phrases(
            items, [identical, identical, identical, identical],
            threshold=0.5)
        self.assertNotEqual(out["play cats"], out["play dogs"])
        self.assertEqual(out["play cats"], out["play the cats"])
        # absent op imposes no constraint
        self.assertEqual(out["play cats"], out["skip the ad"])

    def test_cosine(self):
        self.assertAlmostEqual(review._cosine([1, 0], [1, 0]), 1.0)
        self.assertAlmostEqual(review._cosine([1, 0], [0, 1]), 0.0)
        self.assertEqual(review._cosine([0, 0], [1, 0]), 0.0)


class TestGates(unittest.TestCase):
    def test_all_gates_pass_when_idle_and_resourced(self):
        with patch.object(review, "gpu_stats", return_value=(0, 200)), \
             patch.object(review, "mem_available_mb", return_value=5000):
            ok, reasons = review.gates_ok(
                last_activity=time.time() - 4000,
                task_busy=False, cmd_busy=False, player_playing=False)
        self.assertTrue(ok, reasons)

    def test_recent_activity_blocks(self):
        with patch.object(review, "gpu_stats", return_value=(0, 200)), \
             patch.object(review, "mem_available_mb", return_value=5000):
            ok, reasons = review.gates_ok(
                last_activity=time.time() - 10,
                task_busy=False, cmd_busy=False, player_playing=False)
        self.assertFalse(ok)
        self.assertIn("recent activity", reasons)

    def test_streaming_blocks(self):
        # Exercise the linux gate explicitly regardless of host OS —
        # on Darwin the encoder check is vacuous by design.
        with patch.object(review, "_DARWIN", False), \
             patch.object(review, "gpu_stats", return_value=(35, 300)), \
             patch.object(review, "mem_available_mb", return_value=5000):
            ok, reasons = review.gates_ok(
                last_activity=time.time() - 4000,
                task_busy=False, cmd_busy=False, player_playing=False)
        self.assertFalse(ok)
        self.assertIn("active stream (encoder)", reasons)

    def test_darwin_skips_gpu_gate(self):
        with patch.object(review, "_DARWIN", True), \
             patch.object(review, "gpu_stats",
                          side_effect=AssertionError("must not call")), \
             patch.object(review, "mem_available_mb", return_value=5000):
            ok, reasons = review.gates_ok(
                last_activity=time.time() - 4000,
                task_busy=False, cmd_busy=False, player_playing=False)
        self.assertTrue(ok, reasons)

    def test_missing_signals_defer(self):
        with patch.object(review, "_DARWIN", False), \
             patch.object(review, "gpu_stats", return_value=None), \
             patch.object(review, "mem_available_mb", return_value=None):
            ok, reasons = review.gates_ok(
                last_activity=0, task_busy=False, cmd_busy=False,
                player_playing=None)
        self.assertFalse(ok)
        self.assertIn("gpu signal unavailable", reasons)
        self.assertIn("playback signal unavailable", reasons)


class TestReport(unittest.TestCase):
    def test_render_caps_at_three_and_cites(self):
        eps = [{"episode_size": 1, "route": "task", "op": None,
                "phrase": "skip the ad",
                "interaction_ids": ["i1"], "attempts": 1,
                "statuses": ["ok:task_done"], "user_corrections": 1,
                "first": 1.0}]
        out = '{"recommendations":[' + ",".join(
            '{"kind":"repair","summary":"s%d","evidence":["i1"],'
            '"proposed_change":"p","never":"n","disproof_test":"t"}'
            % i for i in range(5)) + '],"notes":"n"}'
        report = review.render_report(eps, out)
        self.assertIn("corrections=1", report)
        self.assertEqual(report.count("## "), 4)  # 3 recs + episodes hdr

    def test_empty_night(self):
        report = review.render_report([], None)
        self.assertIn("night skipped", report)

    def test_hallucinated_evidence_ids_dropped(self):
        eps = [{"episode_size": 1, "route": "task", "op": None,
                "phrase": "x",
                "interaction_ids": ["a" * 36], "attempts": 1,
                "statuses": ["ok:x"], "user_corrections": 0,
                "first": 1.0}]
        out = ('{"recommendations":[{"kind":"repair","summary":"s",'
               '"evidence":["' + "a" * 36 + '","' + "b" * 36 + '",'
               '"observed twice"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        report = review.render_report(eps, out)
        self.assertIn("a" * 36, report)          # real id kept
        self.assertIn("observed twice", report)  # reason kept
        self.assertNotIn("b" * 36, report)       # confabulated id dropped

    @staticmethod
    def _ep(iids, route="task:x", ops=None, corrections=0,
            statuses=None, first=1.0, span=1.0, service=None, ver=1):
        """Synthetic episode; `first`+`span` place the rows in time so
        session-building (>600s gap = new session) can be exercised.
        `ver` simulates pre-versioning history when None."""
        statuses = statuses or ["ok:x"] * len(iids)
        ops = (ops or []) + [None] * (len(iids) - len(ops or []))
        return {"episode_size": len(iids), "route": route,
                "op": ops[0], "phrase": "x",
                "interaction_ids": iids, "attempts": len(iids),
                "statuses": statuses, "user_corrections": corrections,
                "ops": [o for o in ops if o],
                "by_id": {i: {"route": route, "op": ops[k],
                              "service": service, "ver": ver,
                              "status": statuses[k].split(":")[0],
                              "feedback": ("wrong" if corrections
                                           else None),
                              "created": first + k * span}
                          for k, i in enumerate(iids)},
                "first": first}

    def test_routine_needs_two_sessions(self):
        i1, i2 = "a" * 36, "b" * 36
        # >10 minutes apart = independent sessions
        eps = [self._ep([i1]), self._ep([i2], first=700.0)]
        one = ('{"recommendations":[{"kind":"routine","summary":"s1",'
               '"target":"x","evidence":["' + i1 + '"],'
               '"proposed_change":"p","never":"n","disproof_test":"t"}]}')
        report = review.render_report(eps, one)
        self.assertIn("Held back", report)
        self.assertNotIn("[routine] s1", report)
        two = ('{"recommendations":[{"kind":"routine","summary":"s2",'
               '"target":"x","evidence":["' + i1 + '","' + i2 + '"],'
               '"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        report = review.render_report(eps, two)
        self.assertIn("[routine] s2", report)

    def test_routine_paraphrase_burst_is_one_session(self):
        # The fourth review's gap: "skip the ad" and "skip this ad"
        # four seconds apart must NOT count as two successes — they
        # group differently but share one time-formed session.
        i1, i2 = "a" * 36, "b" * 36
        eps = [self._ep([i1], route="cmd:skip_ad", ops=["skip_ad"]),
               self._ep([i2], route="cmd:skip_ad", ops=["skip_ad"],
                        first=5.0)]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"skip_ad","evidence":["' + i1 + '","' + i2 +
               '"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        self.assertIn("Held back", review.render_report(eps, out))
        # same evidence 20 minutes later = a second session -> passes
        eps[1]["by_id"][i2]["created"] = 1300.0
        self.assertIn("[routine] s", review.render_report(eps, out))

    def test_routine_sequence_targets_held_back(self):
        # Repetitions/order aren't tracked yet — a 'skip twice'
        # routine on single-skip sessions and a pause+volume pair
        # both fail the single-action restriction.
        i1, i2 = "a" * 36, "b" * 36
        eps = [self._ep([i1], route="cmd:skip_ad", ops=["skip_ad"]),
               self._ep([i2], route="cmd:skip_ad", ops=["skip_ad"],
                        first=700.0)]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":["skip_ad","skip_ad"],"evidence":["' + i1 +
               '","' + i2 + '"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        self.assertIn("Held back", review.render_report(eps, out))

    def test_routine_target_must_match_cited_actions(self):
        # The third review's case: pause + volume-up successes five
        # seconds apart supported an ad-skip routine. The cited
        # episodes must themselves show the TARGET action.
        i1, i2 = "a" * 36, "b" * 36
        eps = [self._ep([i1], route="cmd:pause", ops=["pause"]),
               self._ep([i2], route="cmd:volume_step",
                        ops=["volume_step"], first=700.0)]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"skip_ad","evidence":["' + i1 + '","' + i2 +
               '"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        self.assertIn("Held back", review.render_report(eps, out))
        # a routine with NO target can't be verified at all
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"evidence":["' + i1 + '","' + i2 +
               '"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        self.assertIn("Held back", review.render_report(eps, out))
        # matching target + two sessions passes
        eps = [self._ep([i1], route="cmd:skip_ad", ops=["skip_ad"]),
               self._ep([i2], route="cmd:skip_ad", ops=["skip_ad"],
                        first=700.0)]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"skip_ad","evidence":["' + i1 + '","' + i2 +
               '"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        self.assertIn("[routine] s", review.render_report(eps, out))

    def test_routine_needs_distinct_sessions(self):
        i1, i2 = "a" * 36, "b" * 36
        # two ids in ONE episode = one session — not enough (the
        # review's case: a routine built on a single corrected burst)
        eps = [self._ep([i1, i2])]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"x","evidence":["' + i1 + '","' + i2 + '"],'
               '"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        report = review.render_report(eps, out)
        self.assertIn("Held back", report)
        # a corrected episode never counts toward a routine
        eps[0]["user_corrections"] = 1
        report = review.render_report(eps, out)
        self.assertIn("Held back", report)
        # citing the SAME id twice is one session
        eps[0]["user_corrections"] = 0
        dup = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"x","evidence":["' + i1 + '","' + i1 + '"],'
               '"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        report = review.render_report(eps, dup)
        self.assertIn("Held back", report)
        # two distinct successful sessions pass
        eps.append(self._ep(["c" * 36], first=700.0))
        ok = ('{"recommendations":[{"kind":"routine","summary":"s",'
              '"target":"x","evidence":["' + i1 + '","' + "c" * 36 + '"],'
              '"proposed_change":"p","never":"n",'
              '"disproof_test":"t"}]}')
        report = review.render_report(eps, ok)
        self.assertIn("[routine] s", report)

    def test_routine_cited_id_must_itself_succeed(self):
        # a retry's later success can't redeem a cited failure —
        # the cited interaction itself must have status ok
        i_bad, i_ok = "a" * 36, "b" * 36
        eps = [self._ep([i_bad, i_ok],
                       statuses=["unknown:stuck", "ok:x"]),
               self._ep(["c" * 36], first=700.0)]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"x","evidence":["' + i_bad + '","' + "c" * 36 +
               '"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        report = review.render_report(eps, out)
        self.assertIn("Held back", report)

    def test_routine_mixed_goal_episode_excluded(self):
        # pause + volume-up in one episode can't justify a skip_ad
        # routine — the cited rows' own actions are what count
        i1, i2, i3 = "a" * 36, "b" * 36, "c" * 36
        eps = [{"episode_size": 2, "route": "cmd", "op": None,
                "phrase": "x", "interaction_ids": [i1, i2],
                "attempts": 2, "statuses": ["ok:x", "ok:x"],
                "user_corrections": 0, "ops": ["pause", "volume_step"],
                "by_id": {i1: {"route": "cmd:pause", "op": "pause",
                               "status": "ok", "feedback": None,
                               "created": 1.0},
                          i2: {"route": "cmd:volume_step",
                               "op": "volume_step", "status": "ok",
                               "feedback": None, "created": 2.0}},
                "first": 1.0},
               {"episode_size": 1, "route": "task", "op": None,
                "phrase": "x", "interaction_ids": [i3],
                "attempts": 1, "statuses": ["ok:x"],
                "user_corrections": 0, "ops": ["skip_ad"],
                "by_id": {i3: {"route": "cmd:skip_ad", "op": "skip_ad",
                               "status": "ok", "feedback": None,
                               "created": 700.0}},
                "first": 700.0}]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"skip_ad","evidence":["' + i1 + '","' + i3 +
               '"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        report = review.render_report(eps, out)
        self.assertIn("Held back", report)

    def test_routine_target_names_the_service(self):
        # Round-6: successful searches on disney+ and netflix 15 min
        # apart must NOT evidence 'play bluey on disney plus' — the
        # target names action AND service, and searches are a
        # different action entirely.
        i1, i2 = "a" * 36, "b" * 36
        eps = [self._ep([i1], route="task:grammar:media_search",
                        ops=["bluey"], service="disney plus"),
               self._ep([i2], route="task:grammar:media_search",
                        ops=["frozen"], service="netflix",
                        first=900.0)]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"media_play on disney plus","evidence":["'
               + i1 + '","' + i2 + '"],"proposed_change":"p",'
               '"never":"n","disproof_test":"t"}]}')
        self.assertIn("Held back", review.render_report(eps, out))
        # two real media_play sessions on disney+ DO evidence it
        eps = [self._ep([i1], route="task:grammar:media_play",
                        ops=["bluey"], service="disney plus"),
               self._ep([i2], route="task:grammar:media_play",
                        ops=["arthur"], service="disney plus",
                        first=900.0)]
        self.assertIn("[routine] s", review.render_report(eps, out))
        # and a bare 'media_play' target no longer matches serviced
        # rows — the service is part of the action
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"media_play","evidence":["' + i1 + '","' + i2
               + '"],"proposed_change":"p","never":"n",'
               '"disproof_test":"t"}]}')
        self.assertIn("Held back", review.render_report(eps, out))

    def test_unversioned_media_rows_give_no_evidence(self):
        # Round-7: searches recorded by the OLD controller (no ver)
        # were stamped as plays — they can't establish which action
        # ran, so they evidence nothing at all.
        i1, i2 = "a" * 36, "b" * 36
        eps = [self._ep([i1], route="task:grammar:media_play",
                        ops=["bluey"], service="disney plus", ver=None),
               self._ep([i2], route="task:grammar:media_play",
                        ops=["frozen"], service="disney plus",
                        first=900.0, ver=None)]
        out = ('{"recommendations":[{"kind":"routine","summary":"s",'
               '"target":"media_play on disney plus","evidence":["'
               + i1 + '","' + i2 + '"],"proposed_change":"p",'
               '"never":"n","disproof_test":"t"}]}')
        self.assertIn("Held back", review.render_report(eps, out))


if __name__ == "__main__":
    unittest.main()
