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
import re

_YT = (
    re.compile(r"open\s+(?:up\s+)?youtube\s+(?:and|to)\s+"
               r"(?:play|watch|search for|find)\s+(.+)$", re.I),
    re.compile(r"(?:play|watch|put on|show me|search for)\s+"
               r"(.+?)\s+on\s+youtube$", re.I),
)
_SEARCH = (
    re.compile(r"search\s+(?:for\s+)?(.+)$", re.I),
    re.compile(r"find\s+(?:the\s+)?(.+?)\s+(?:website|site)$", re.I),
    re.compile(r"(?:google|look up|look for)\s+(.+)$", re.I),
)
_OPEN = re.compile(r"(?:open|launch|start)\s+(.+)$", re.I)
_GO_TO = re.compile(r"(?:go to|visit|browse to)\s+(.+)$", re.I)
_DEVIN = (re.compile(r"\bdevin\b", re.I),
          re.compile(r"\b(?:conversation|session|thread)\b", re.I))
_SITE_TAIL = re.compile(r"\s+(?:website|site)$", re.I)

# Filler ASR inserts that must not break a pattern: "open UP youtube",
# "PLEASE play". Articles stay — they carry meaning inside titles
# ("the a team" != "team").
_FILLER = re.compile(
    r"\b(?:please|kindly|just|actually|basically|up|hey|um|uh)\b", re.I)


def _norm(t):
    return re.sub(r"\s+", " ", _FILLER.sub(" ", t)).strip()


def _clean(q):
    return _SITE_TAIL.sub("", q.strip().rstrip("."))


def parse(text):
    t = _norm(text)
    # Media/web intents first — "play jam session on youtube" must not
    # become a devin task just because it contains the word "session".
    for p in _YT:
        m = p.match(t)
        if m:
            return {"kind": "youtube_play", "q": m.group(1).strip().rstrip(".")}
    for p in _SEARCH:
        m = p.match(t)
        if m:
            return {"kind": "search", "q": _clean(m.group(1))}
    if any(p.search(t) for p in _DEVIN):
        return {"kind": "devin", "text": t}
    m = _OPEN.match(t)
    if m:
        return {"kind": "open", "thing": m.group(1).strip()}
    m = _GO_TO.match(t)
    if m:
        return {"kind": "go_to", "thing": m.group(1).strip()}
    return None
