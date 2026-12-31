"""Intent ordering: media/web intents must beat devin — 'session' or
'conversation' inside a youtube/search phrase is not a devin request."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "agent"))
import intents  # noqa: E402


class TestIntentOrdering(unittest.TestCase):
    def test_youtube_beats_devin_words(self):
        self.assertEqual(
            intents.parse("play jam session on youtube")["kind"],
            "youtube_play")
        self.assertEqual(
            intents.parse("play the latest conversation on youtube")
            ["kind"], "youtube_play")

    def test_search_beats_devin_words(self):
        self.assertEqual(
            intents.parse("search for tmux session")["kind"], "search")

    def test_devin_still_works(self):
        r = intents.parse("ask devin to fix the flaky test")
        self.assertEqual(r["kind"], "devin")
        r = intents.parse("open a devin session about the parser")
        self.assertEqual(r["kind"], "devin")

    def test_youtube_query_captured(self):
        r = intents.parse("play mrbeast on youtube")
        self.assertEqual(r["kind"], "youtube_play")
        self.assertIn("mrbeast", r["q"])

    def test_open_up_youtube_variants(self):
        # The "open up youtube" ASR variant must not fall through to the
        # generic open/VLM path (regression: three wasted VLM clicks on
        # a new-tab shortcut tile).
        for t, q in (
                ("open up youtube and play elias orkowski",
                 "elias orkowski"),
                ("open youtube and play blippi", "blippi"),
                ("open youtube to play jazz", "jazz"),
                ("open youtube and watch the news", "the news"),
                ("open youtube and search for cats", "cats")):
            r = intents.parse(t)
            self.assertEqual(r["kind"], "youtube_play", t)
            self.assertEqual(r["q"], q, t)

    def test_filler_words_normalized(self):
        # ASR inserts like 'up'/'please' must not break a pattern —
        # but articles survive ('the a team' keeps its 'the').
        r = intents.parse("please open up youtube and play cats")
        self.assertEqual(r["kind"], "youtube_play")
        self.assertEqual(r["q"], "cats")
        r = intents.parse("play the a team on youtube")
        self.assertEqual(r["kind"], "youtube_play")
        self.assertEqual(r["q"], "the a team")

    def test_open_and_go_to(self):
        self.assertEqual(intents.parse("open spotify")["kind"], "open")
        self.assertEqual(intents.parse("go to gmail")["kind"], "go_to")

    def test_plain_text_returns_none(self):
        self.assertIsNone(intents.parse("how tall is the eiffel tower"))


if __name__ == "__main__":
    unittest.main()
