#!/usr/bin/env python3
"""stream-remote — shared utterance -> intent grammar.

ONE parser for every OS agent. The agents differ in *executors*
(marionette-scoped Firefox on Linux, desktop-wide helper on macOS),
never in what an utterance means. Adding a phrase shape here gives it
to every host at once; per-OS gaps are explicit `unsupported` results,
not silent VLM wanderings.

parse(text) -> {"kind": ..., ...} or None (freeform -> VLM tier).
Kinds:
  youtube_play  {q}       "play X on youtube" / "open youtube and play X"
  search        {q}       "search for X" / "find X website" / "google X"
  open          {thing}   "open/launch/start X"
  go_to         {thing}   "go to/visit/browse to X"
  devin         {text}    anything mentioning devin/conversation/thread
"""
import json
import os
import re
import urllib.parse

# Trailing politeness lives INSIDE patterns now — stripping it in
# _norm once ate whole titles ("play Thank You" -> bare "play").
_TAIL_OPT = r"(?:\s+(?:please|thanks|thank\s+you|kindly|ok|okay)\b)*\s*$"
# The playback verb vocabulary is ONE fragment — every pattern and
# the site_url guard below consume it, so a new verb can't leak
# through a list one of them forgot to update.
_PLAY = r"(?:play|watch|put\s+on|show\s+me|listen(?:\s+to)?|" \
        r"search\s+for|find)"
_YT = (
    re.compile(r"open\s+(?:up\s+)?youtube\s+(?:and|to)\s+"
               + _PLAY + r"\s+(.+)$", re.I),
    re.compile(_PLAY + r"\s+(.+?)\s+on\s+youtube\b" + _TAIL_OPT, re.I),
)
# A playback frame with no title. It must still parse BEFORE _OPEN —
# the leftover "youtube and play" once slugged to youtubeandplay.com.
_YT_BARE = (
    re.compile(r"open\s+(?:up\s+)?youtube\s+(?:and|to)\s+"
               + _PLAY + r"\b" + _TAIL_OPT, re.I),
    re.compile(_PLAY + r"\s+on\s+youtube\b" + _TAIL_OPT, re.I),
)
_SEARCH = (
    re.compile(r"search\s+(?:for\s+)?(.+)$", re.I),
    re.compile(r"find\s+(?:the\s+)?(.+?)\s+(?:website|site)\b"
               + _TAIL_OPT, re.I),
    re.compile(r"(?:google|look up|look for)\s+(.+)$", re.I),
)
_OPEN = re.compile(r"(?:open|launch|start)\s+(?:up\s+)?(.+)$", re.I)
_GO_TO = re.compile(r"(?:go to|visit|browse to)\s+(.+)$", re.I)
_DEVIN = (re.compile(r"\bdevin\b", re.I),
          re.compile(r"\b(?:conversation|session|thread)\b", re.I))
_SITE_TAIL = re.compile(r"\s+(?:website|site)\s*$", re.I)

# Leading fillers are stripped pre-parse; trailing fillers only drop
# from a captured arg while a content word survives — a title that IS
# all filler words ("Thank You", "Please Please Please") stays whole.
_LEAD_FILLER = re.compile(
    r"^(?:\s*(?:please|kindly|just|actually|basically|hey|um|uh)\b)+",
    re.I)
_FILLER_TAIL = {"please", "thanks", "thank", "you", "kindly",
                "ok", "okay"}


def _norm(t):
    t = _LEAD_FILLER.sub("", t.strip())
    return re.sub(r"\s+", " ", t).strip()


def _arg_clean(q):
    words = q.strip().rstrip(".").split()
    last = -1
    for i, w in enumerate(words):
        if w.lower().strip(".,!?") not in _FILLER_TAIL:
            last = i
    if last >= 0:
        words = words[:last + 1]
    return " ".join(words)


def _clean(q):
    return _arg_clean(_SITE_TAIL.sub("", _arg_clean(q)))


def parse(text):
    t = _norm(text)
    # Media/web intents first — "play jam session on youtube" must not
    # become a devin task just because it contains the word "session".
    for p in _YT:
        m = p.match(t)
        if m:
            return {"kind": "youtube_play", "q": _arg_clean(m.group(1))}
    for p in _YT_BARE:
        if p.match(t):
            return {"kind": "needs_title"}
    for p in _SEARCH:
        m = p.match(t)
        if m:
            return {"kind": "search", "q": _clean(m.group(1))}
    if any(p.search(t) for p in _DEVIN):
        return {"kind": "devin", "text": t}
    m = _OPEN.match(t)
    if m:
        return {"kind": "open", "thing": _clean(m.group(1))}
    m = _GO_TO.match(t)
    if m:
        return {"kind": "go_to", "thing": _clean(m.group(1))}
    return None


# ---------- model router + route memory (shared by both agents) ----------

CLASSIFY_SYS = """Map the request to exactly one intent. Reply ONLY
with one JSON object, choosing from:
{"kind":"youtube_play","q":"<video/channel title>"}
  — wants a YouTube video or channel played/searched/opened
{"kind":"search","q":"<query>"}
  — web search / google / look up
{"kind":"open","thing":"<site or app name>"}
  — open/launch/start a named site or app
{"kind":"go_to","thing":"<site name>"}
  — go to / visit / navigate to a named site
{"kind":"task"}
  — needs on-screen actions, or you are unsure, or anything else
Rules: copy the user's words verbatim into q/thing — never translate,
expand, or guess content; never output actions, keys, or coordinates;
when unsure, answer task."""


def valid_intent(d):
    """Shape-check an intent dict from an untrusted source (model output
    or the controller's recall hint). Returns a clean intent or None."""
    if not isinstance(d, dict):
        return None
    kind = d.get("kind")
    if kind in ("youtube_play", "search"):
        v = d.get("q")
        if isinstance(v, str) and 0 < len(v) <= 120:
            return {"kind": kind, "q": v}
    elif kind in ("open", "go_to"):
        v = d.get("thing")
        if isinstance(v, str):
            # Classifier often keeps the tail word: "quest diagnostics
            # site" must slug to questdiagnostics.com.
            v = re.sub(r"\s+(?:website|web ?site|site|page|app)$", "",
                       v.strip())
            if 0 < len(v) <= 80:
                return {"kind": kind, "thing": v}
    return None


def parse_classify_reply(raw):
    """Parse one model reply for the router; 'task' and junk both
    return None so callers fall through to the VLM tier unchanged."""
    try:
        d = json.loads(raw.strip()
                       .removeprefix("```json").removesuffix("```")
                       .strip())
    except Exception:
        return None
    if isinstance(d, dict) and d.get("kind") == "task":
        return None
    return valid_intent(d)


def route_hint():
    """Controller-supplied recall: a proven recipe from a similar past
    utterance, plus the source interaction id so its feedback can be
    traced back. Validated exactly like model output."""
    raw = os.environ.get("STREAM_REMOTE_ROUTE_HINT")
    if not raw:
        return None, None
    try:
        d = json.loads(raw)
    except Exception:
        return None, None
    src = d.pop("src", None) if isinstance(d, dict) else None
    return valid_intent(d), src if isinstance(src, str) else None


# ---------- destinations: ONE table + encoding for every host ----------
#
# A query is user content — it must be percent-encoded the same way on
# every host (Linux once built the URL with raw text: "simon &
# garfunkel" truncated at &, "c++" decoded to spaces).

SITES = {
    "youtube": "https://www.youtube.com/",
    "twitch": "https://www.twitch.tv/",
    "netflix": "https://www.netflix.com/",
    "reddit": "https://www.reddit.com/",
    "disney+": "https://www.disneyplus.com/",
    "disney plus": "https://www.disneyplus.com/",
    "disneyplus": "https://www.disneyplus.com/",
    "google play": "https://play.google.com/",
    "hulu": "https://www.hulu.com/",
    "gmail": "https://mail.google.com/",
    "github": "https://github.com/",
    "spotify": "https://open.spotify.com/",
    "twitter": "https://x.com/",
    "x": "https://x.com/",
}


def youtube_search_url(q):
    return ("https://www.youtube.com/results?search_query="
            + urllib.parse.quote_plus(q))


def google_search_url(q):
    return ("https://www.google.com/search?q="
            + urllib.parse.quote_plus(q))


def site_url(name):
    """Spoken site name -> a safe navigation URL: the shared alias
    table, an explicit domain, or the multiword slug guess
    ("quest diagnostics" -> questdiagnostics.com). None when nothing
    applies — a bare unknown word must not become a navigation."""
    site = re.sub(r"^(?:the|a|an)\s+", "",
                  name.lower().strip().rstrip("."))
    if site in SITES:
        return SITES[site]
    if re.fullmatch(r"[\w.-]+\.(com|net|org|io|dev|tv|app|ai|co|me)",
                    site):
        return f"https://{site}/"
    # A leftover command frame is not a site name — "youtube and play"
    # once guessed youtubeandplay.com. The guard draws on the same
    # _PLAY vocabulary as the grammar (plus the verbs' head words, so
    # "to put on"/"and search" can't slip past). Aliases above are
    # checked first and cover real names containing these words.
    if re.search(r"\b(?:" + _PLAY +
                 r"|put|show|listen|search)\b", site):
        return None
    slug = re.sub(r"[^a-z0-9]", "", site)
    if 4 <= len(slug) <= 30 and " " in site:
        return f"https://{slug}.com/"
    return None
