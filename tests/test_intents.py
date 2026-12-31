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
                ("open youtube and watch the news", "the news")):
            r = intents.parse(t)
            self.assertEqual(r["kind"], "youtube_play", t)
            self.assertEqual(r["q"], q, t)
        # an explicit search verb yields the search action, not a play
        r = intents.parse("open youtube and search for cats")
        self.assertEqual(r["kind"], "youtube_search")
        self.assertEqual(r["q"], "cats")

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
        # slug-guessing is gone — only explicit URLs and known aliases
        # navigate; 'quest diagnostics' honestly misses to a lookup
        r = intents.parse("open the quest diagnostics site")
        self.assertEqual(r["kind"], "open")
        self.assertIsNone(intents.site_url(r["thing"]))
        r = intents.parse("go to the disney plus site")
        self.assertEqual(intents.site_url(r["thing"]),
                         "https://www.disneyplus.com/")
        # an explicit URL still navigates directly
        self.assertEqual(intents.site_url("example.com"),
                         "https://example.com/")

    def test_media_play_parses_both_word_orders(self):
        # 'open bluey on disney plus' is a title+service request — the
        # title once slugged into a fabricated domain
        r = intents.parse("open bluey on disney plus")
        self.assertEqual(r["kind"], "media_play")
        self.assertEqual(r["q"], "bluey")
        self.assertEqual(r["service"], "disney plus")
        r = intents.parse("watch stranger things on netflix")
        self.assertEqual(r["kind"], "media_play")
        self.assertEqual(r["q"], "stranger things")
        self.assertEqual(r["service"], "netflix")
        r = intents.parse("open netflix and play stranger things")
        self.assertEqual(r["kind"], "media_play")
        self.assertEqual(r["q"], "stranger things")
        self.assertEqual(r["service"], "netflix")

    def test_media_play_service_boundaries(self):
        # Round-5: every alias spelling reaches the SAME path — a '+'
        # can't satisfy \b, and terminal punctuation is consumed.
        # Round-6: punctuation mixes freely with trailing politeness.
        for t in ("open bluey on disney+",
                  "open bluey on disney plus.",
                  "open bluey on disneyplus",
                  "open bluey on disney+, please",
                  "open disney+ and play bluey"):
            r = intents.parse(t)
            self.assertEqual(r["kind"], "media_play", t)
            self.assertEqual(r["service"], "disney plus", t)
            self.assertEqual(r["q"], "bluey", t)
        # 'disneyland' is not an alias — honest open/search, no media
        r = intents.parse("open bluey on disneyland")
        self.assertEqual(r["kind"], "open")
        self.assertIsNone(intents.site_url(r["thing"]))
        self.assertIsNone(intents.service_key("disneyland"))

    def test_media_play_search_is_not_autoplay(self):
        # search and play are DISTINCT kinds end-to-end — a flag was
        # dropped at recall once and a learned search began playback
        r = intents.parse("search for bluey on disney plus")
        self.assertEqual(r["kind"], "media_search")
        self.assertEqual(r["q"], "bluey")
        self.assertEqual(r["service"], "disney plus")
        r = intents.parse("find bluey on netflix")
        self.assertEqual(r["kind"], "media_search")
        r = intents.parse("play bluey on hulu")
        self.assertEqual(r["kind"], "media_play")

    def test_youtube_search_shows_results_not_a_click(self):
        # 'search for X on youtube' opens results and STOPS — no
        # first-result click for an explicit search
        r = intents.parse("search for bluey on youtube")
        self.assertEqual(r["kind"], "youtube_search")
        self.assertEqual(r["q"], "bluey")
        r = intents.parse("open youtube and search for bluey")
        self.assertEqual(r["kind"], "youtube_search")
        r = intents.parse("open youtube and play bluey")
        self.assertEqual(r["kind"], "youtube_play")

    def test_word_tail_letters_are_not_padding(self):
        # Round-7: 'ok' inside 'book'/'hook' once stripped — a filler
        # needs a separator BEFORE it too, not just \b after.
        r = intents.parse("open disney plus and play the jungle book")
        self.assertEqual(r["kind"], "media_play")
        self.assertEqual(r["q"], "the jungle book")
        r = intents.parse("open youtube and play hook")
        self.assertEqual(r["kind"], "youtube_play")
        self.assertEqual(r["q"], "hook")
        # controls: real padding still strips, punctuation mixes in
        r = intents.parse("open youtube and play jazz, please!")
        self.assertEqual(r["q"], "jazz")
        r = intents.parse("play ok go on youtube")
        self.assertEqual(r["q"], "ok go")

    def test_search_without_for_still_names_the_service(self):
        # 'search X on S' (no 'for') once fell through to a generic
        # Google search
        r = intents.parse("search bluey on disney plus")
        self.assertEqual(r["kind"], "media_search")
        self.assertEqual(r["service"], "disney plus")
        r = intents.parse("search bluey on youtube")
        self.assertEqual(r["kind"], "youtube_search")

    def test_titles_ending_in_politeness_words_survive(self):
        # Round-5: a delimited title is verbatim — 'I Want to Thank
        # You' ends before 'on youtube', so every word is content.
        r = intents.parse("play i want to thank you on youtube")
        self.assertEqual(r["kind"], "youtube_play")
        self.assertEqual(r["q"], "i want to thank you")
        r = intents.parse("watch i want to thank you on netflix")
        self.assertEqual(r["q"], "i want to thank you")

    def test_open_up_does_not_swallow_destination(self):
        # "open up" is a phrasal verb — the destination must not keep
        # the "up" (was: thing="up youtube" -> upyoutube.com)
        r = intents.parse("open up youtube")
        self.assertEqual(r["kind"], "open")
        self.assertEqual(r["thing"], "youtube")
        r = intents.parse("open up reddit")
        self.assertEqual(r["thing"], "reddit")

    def test_fillers_never_strip_inside_queries(self):
        # mid-phrase fillers are title content — only the edges strip
        r = intents.parse("play hey jude on youtube")
        self.assertEqual(r["q"], "hey jude")
        r = intents.parse("play dont stop believin on youtube")
        self.assertEqual(r["q"], "dont stop believin")
        r = intents.parse("look up flights to denver")
        self.assertEqual(r["kind"], "search")
        self.assertEqual(r["q"], "flights to denver")
        # but leading/trailing fillers still normalise
        r = intents.parse("please play cats on youtube please")
        self.assertEqual(r["q"], "cats")

    def test_all_filler_titles_survive(self):
        # The third review's case: a title made ONLY of politeness
        # words was stripped entirely, leaving a bare playback frame
        # that fell through to site guessing (youtubeandplay.com).
        for t in ("open youtube and play thank you",
                  "play thank you on youtube",
                  "open youtube and play please please please"):
            r = intents.parse(t)
            self.assertEqual(r["kind"], "youtube_play", t)
            self.assertNotEqual(r["q"], "", t)
        self.assertEqual(
            intents.parse("open youtube and play thank you")["q"],
            "thank you")

    def test_bare_playback_frame_needs_title_not_a_website(self):
        # "open youtube and play" with the title eaten must ASK for it
        # — never let the leftover reach generic site guessing.
        for t in ("open youtube and play", "open youtube to play",
                  "play on youtube", "watch on youtube",
                  "open youtube to put on", "open youtube and listen"):
            r = intents.parse(t)
            self.assertEqual(r, {"kind": "needs_title"}, t)
        # and a verb remnant can never slug-guess a domain
        self.assertIsNone(intents.site_url("youtube and play"))
        self.assertIsNone(intents.site_url("netflix and watch"))
        self.assertIsNone(intents.site_url("youtube to put on"))

    def test_all_playback_verbs_share_one_vocabulary(self):
        # put on / show me / listen to once fell OUT of the 'open
        # youtube' frame while staying in the 'on youtube' frame —
        # the leftover slugged to a guessed domain.
        for t, q in (("open youtube to put on jazz", "jazz"),
                     ("open youtube and listen to bach", "bach"),
                     ("open youtube and show me cats", "cats"),
                     ("put on jazz on youtube", "jazz"),
                     ("listen to bach on youtube", "bach"),
                     ("show me cats on youtube", "cats")):
            r = intents.parse(t)
            self.assertEqual(r["kind"], "youtube_play", t)
            self.assertEqual(r["q"], q, t)

    def test_polite_modals_reach_the_grammar(self):
        # 'could you ...' once missed every pattern and fell into
        # recall, where a generic search recipe absorbed the explicit
        # destination ('Frozen on YouTube' googled + click).
        r = intents.parse("could you search for frozen on youtube")
        self.assertEqual(r["kind"], "youtube_search")
        self.assertEqual(r["q"], "frozen")
        r = intents.parse("would you play jazz on youtube")
        self.assertEqual(r["kind"], "youtube_play")
        self.assertEqual(r["q"], "jazz")
        r = intents.parse("can you open bluey on disney plus")
        self.assertEqual(r["kind"], "media_play")
        self.assertEqual(r["service"], "disney plus")

    def test_destination_punctuation_does_not_break_aliases(self):
        # 'open youtube!' / 'go to netflix?' once left Google open —
        # terminal punctuation normalizes at the destination match.
        self.assertEqual(intents.site_url("youtube!"),
                         intents.SITES["youtube"])
        self.assertEqual(intents.site_url("netflix?"),
                         intents.SITES["netflix"])
        r = intents.parse("open youtube!")
        self.assertEqual(intents.site_url(r["thing"]),
                         intents.SITES["youtube"])
        # a real app name keeps working ('Hook.')
        self.assertIsNotNone(intents.site_url("example.com."))

    def test_search_for_with_no_title_asks_for_one(self):
        # 'open youtube and search for' — the optional word
        # backtracked and the literal 'for' became the query.
        r = intents.parse("open youtube and search for")
        self.assertEqual(r["kind"], "needs_title")
        r = intents.parse("open netflix and search for")
        self.assertEqual(r["kind"], "needs_title")
        self.assertEqual(r["service"], "netflix")
        # control: a title that genuinely begins 'for ...'
        r = intents.parse("search for for all mankind on youtube")
        self.assertEqual(r["kind"], "youtube_search")
        self.assertEqual(r["q"], "for all mankind")

    def test_plain_text_returns_none(self):
        self.assertIsNone(intents.parse("how tall is the eiffel tower"))


if __name__ == "__main__":
    unittest.main()
