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
  youtube_search {q}      "search for X on youtube" — results, no autoplay
  media_play    {q,svc}   "open/play/watch X on netflix|disney plus|..."
  media_search  {q,svc}   "search for X on S" — the app's own results page
  needs_title   {}        a playback frame with no title — ask for it
  search        {q}       "search for X" / "find X website" / "google X"
  open          {thing}   "open/launch/start X"
  go_to         {thing}   "go to/visit/browse to X"
  devin         {text}    anything mentioning devin/conversation/thread

Search and play are DISTINCT kinds through the whole pipeline —
parsing, classification, storage, recall and execution — because a
flag once got dropped at recall and a learned "search" became a
"find and play". The verb lives in the recipe's stored frame, so a
play request can never recall a search recipe (or vice versa).
"""
import json
import os
import re
import urllib.parse

# Trailing politeness lives INSIDE patterns now — stripping it in
# _norm once ate whole titles ("play Thank You" -> bare "play").
# Trailing politeness/terminal punctuation lives OUTSIDE the arg
# boundary, in any order — "Disney+, please" and "Netflix. thanks!"
# are the same service. \b anchors the politeness words so a trailing
# "ok go" can't be eaten ("ok" consumes, "go" refuses -> no match).
_TAIL_OPT = (r"(?:(?:please|thanks|thank\s+you|kindly|ok|okay)\b"
             r"|[\s.,!?])*$")
# The playback verb vocabulary is ONE fragment — every pattern and
# the site_url guard below consume it, so a new verb can't leak
# through a list one of them forgot to update.
_PLAY = r"(?:play|watch|put\s+on|show\s+me|listen(?:\s+to)?|" \
        r"search(?:\s+for)?|find)"
_SEARCH_VERBS = ("search", "find")
_YT = (
    re.compile(r"open\s+(?:up\s+)?youtube\s+(?:and|to)\s+"
               r"(?P<v>" + _PLAY + r")\s+(?P<t>.+)$", re.I),
    re.compile(r"(?P<v>" + _PLAY + r")\s+(?P<t>.+?)\s+on\s+youtube\b"
               + _TAIL_OPT, re.I),
)
# A playback frame with no title. It must still parse BEFORE _OPEN —
# the leftover "youtube and play" once slugged to youtubeandplay.com.
_YT_BARE = (
    re.compile(r"open\s+(?:up\s+)?youtube\s+(?:and|to)\s+"
               + _PLAY + r"\b" + _TAIL_OPT, re.I),
    re.compile(_PLAY + r"\s+on\s+youtube\b" + _TAIL_OPT, re.I),
)
# Streaming services the grammar recognizes separately from titles —
# "open Bluey on Disney Plus" is a media request, never a website
# guess (was: blueyondisneyplus.com). ONE table for the parse regex,
# service_key and valid_intent, so a name can't slip one list and not
# another ("disneyland" is NOT Disney+; gmail/github are not players).
SERVICES = {
    "netflix": "https://www.netflix.com/",
    "hulu": "https://www.hulu.com/",
    "twitch": "https://www.twitch.tv/",
    "spotify": "https://open.spotify.com/",
    "disney+": "https://www.disneyplus.com/",
    "disney plus": "https://www.disneyplus.com/",
    "disneyplus": "https://www.disneyplus.com/",
}
_SVC_ALIASES = {"disney+": "disney plus", "disneyplus": "disney plus",
                "disney": "disney plus"}
_SERVICE = ("(?:" + "|".join(
    re.escape(k).replace(r"\ ", r"\s+")
    for k in sorted(SERVICES, key=len, reverse=True)) + ")")
# A service must be followed by whitespace, terminal punctuation or
# the end — \b fails after '+' since + is not a word character.
_SVC_END = r"(?=[\s.,!?]|$)"
_MEDIA = (
    # "watch/play/open TITLE on|in SERVICE" — the title is delimited
    # by the service boundary, so it is preserved VERBATIM: a "thank
    # you" inside it is title content, not padding.
    re.compile(r"(?:open|launch|start)\s+(?:up\s+)?"
               r"(?P<t>.+?)\s+(?:on|in)\s+(?P<s>" + _SERVICE + r")"
               + _SVC_END + _TAIL_OPT, re.I),
    re.compile(r"(?P<v>" + _PLAY + r")\s+(?P<t>.+?)\s+(?:on|in)\s+"
               r"(?P<s>" + _SERVICE + r")" + _SVC_END + _TAIL_OPT, re.I),
    # "open SERVICE and|to VERB TITLE"
    re.compile(r"open\s+(?:up\s+)?(?P<s>" + _SERVICE + r")"
               r"\s+(?:and|to)\s+(?P<v>" + _PLAY + r")\s+(?P<t>.+)$",
               re.I),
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

# Leading fillers are stripped pre-parse. Trailing politeness drops
# from a captured arg as whole TOKENS — "thank you" is one token, and
# bare "you" never is — so "Someone Like You" keeps its "you" while
# "jazz please" still cleans. A title made only of politeness words
# ("Thank You", "Please Please Please") stays whole.
# Leading politeness and modal openers strip before parsing — "could
# you search for X on youtube" is the same request as "search for X on
# youtube". Without them a polite variation missed the grammar and
# fell into recall, where a generic recipe absorbed the destination.
_LEAD_FILLER = re.compile(
    r"^(?:\s*(?:please|kindly|just|actually|basically|hey|um|uh|could|"
    r"would|will|can|do|does|should|you)\b)+",
    re.I)
# Only single-word padding strips from a captured arg's tail — "thank
# you"/"thank"/"you" are too title-shaped to eat ("I Want to Thank
# You", "Someone Like You"). A filler word must be preceded by
# whitespace or punctuation, not just followed by \b — "book"/"hook"
# must not lose their trailing "ok". Punctuation mixes freely with
# the words ("jazz, please") since it can never be title content at
# the tail. Outside an arg boundary the same words stay consumable
# via _TAIL_OPT.
_TAIL_TOK = re.compile(
    r"(?:[\s.,!?]+(?:please|thanks|kindly|ok|okay)\b)+[\s.,!?]*$",
    re.I)
_FILLER_WORDS = {"please", "thanks", "thank", "you", "kindly",
                 "ok", "okay"}


def _norm(t):
    t = _LEAD_FILLER.sub("", t.strip())
    return re.sub(r"\s+", " ", t).strip()


def _arg_clean(q):
    q = q.strip().rstrip(".,")
    while True:
        m = _TAIL_TOK.search(q)
        if not m:
            return q
        head = q[:m.start()].strip()
        if not head or all(w.lower().strip(".,!?") in _FILLER_WORDS
                           for w in head.split()):
            return q
        q = head


def _clean(q):
    return _arg_clean(_SITE_TAIL.sub("", _arg_clean(q)))


def parse(text):
    t = _norm(text)
    # Media/web intents first — "play jam session on youtube" must not
    # become a devin task just because it contains the word "session".
    for i, p in enumerate(_YT):
        m = p.match(t)
        if m:
            # Pattern 1 is delimited by "on youtube" — the capture is
            # verbatim title text ("play i want to thank you on
            # youtube" keeps all of it). Pattern 0 runs to the end, so
            # its tail still gets the politeness pass.
            q = m.group("t").strip()
            v = (m.groupdict().get("v") or "").split()
            # "search for" with nothing after it: the optional word
            # backtracks and the literal "for" lands in the capture.
            if (q.lower() == "for"
                    and v and v[0].lower() in _SEARCH_VERBS):
                return {"kind": "needs_title"}
            kind = ("youtube_search"
                    if v and v[0].lower() in _SEARCH_VERBS
                    else "youtube_play")
            return {"kind": kind, "q": _arg_clean(q) if i == 0 else q}
    for p in _YT_BARE:
        if p.match(t):
            return {"kind": "needs_title"}
    for i, p in enumerate(_MEDIA):
        m = p.match(t)
        if m:
            svc = service_key(m.group("s"))
            if svc in SERVICES:
                q = m.group("t").strip()
                if i == 2:
                    q = _arg_clean(q)
                v = (m.groupdict().get("v") or "").split()
                if (q.lower() == "for"
                        and v and v[0].lower() in _SEARCH_VERBS):
                    return {"kind": "needs_title", "service": svc}
                kind = ("media_search"
                        if v and v[0].lower() in _SEARCH_VERBS
                        else "media_play")
                return {"kind": kind, "q": q, "service": svc}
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
  — wants a YouTube video or channel PLAYED
{"kind":"youtube_search","q":"<search terms>"}
  — wants YouTube search RESULTS shown ("search for X on youtube");
  never picks a video
{"kind":"media_play","q":"<title>","service":"<service>"}
  — wants a title PLAYED on a named streaming service
  (netflix, disney plus, hulu, twitch, spotify)
{"kind":"media_search","q":"<title>","service":"<service>"}
  — wants the service's own search RESULTS shown
  ("search for X on netflix"); never starts playback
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
    if kind in ("youtube_play", "youtube_search", "search"):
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
    elif kind in ("media_play", "media_search"):
        q, s = d.get("q"), d.get("service")
        if (isinstance(q, str) and 0 < len(q) <= 120
                and isinstance(s, str)):
            s = service_key(s)
            if s in SERVICES:
                return {"kind": kind, "q": q, "service": s}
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

# SITES = SERVICES + non-player destinations — one mapping for the
# streaming entries so a URL can't be fixed in one table and not the
# other. SERVICES ⊆ SITES by construction.
SITES = {
    "youtube": "https://www.youtube.com/",
    "reddit": "https://www.reddit.com/",
    "google play": "https://play.google.com/",
    "gmail": "https://mail.google.com/",
    "github": "https://github.com/",
    "twitter": "https://x.com/",
    "x": "https://x.com/",
    **SERVICES,
}


def youtube_search_url(q):
    return ("https://www.youtube.com/results?search_query="
            + urllib.parse.quote_plus(q))


def google_search_url(q):
    return ("https://www.google.com/search?q="
            + urllib.parse.quote_plus(q))


def service_key(s):
    """Normalize a spoken service name to its SERVICES alias key —
    'Disney+' -> 'disney plus'. Anything off the explicit alias list
    returns None: 'disneyland' is not Disney+."""
    s = re.sub(r"\s+", " ", s.lower().strip().rstrip(".,!?"))
    s = _SVC_ALIASES.get(s, s)
    return s if s in SERVICES else None


def site_url(name):
    """Spoken site name -> a navigation URL: the shared alias table or
    an explicit domain ONLY. An unmatched name is looked up as a
    search, never slug-guessed into a domain — 'open Bluey on Disney
    Plus' and 'open Bluey season two' once became blueyondisneyplus.com
    and blueyseasontwo.com."""
    site = re.sub(r"^(?:the|a|an)\s+", "",
                  name.lower().strip().rstrip(".,!?"))
    if site in SITES:
        return SITES[site]
    if re.fullmatch(r"[\w.-]+\.(com|net|org|io|dev|tv|app|ai|co|me)",
                    site):
        return f"https://{site}/"
    return None
