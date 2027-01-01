"""SQLite request ledger: atomic reserve, replay-safe results, 24h retention."""
import json
import re
import sqlite3
import threading
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    body      TEXT NOT NULL,
    status    TEXT NOT NULL DEFAULT 'pending',
    code      TEXT,
    message   TEXT,
    observed  TEXT,
    created   REAL NOT NULL,
    updated   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS utterances (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    login     TEXT NOT NULL,
    text      TEXT NOT NULL,
    matched   INTEGER NOT NULL,
    op        TEXT,
    created   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS interactions (
    interaction_id TEXT PRIMARY KEY,
    phrase    TEXT,
    route     TEXT,
    op        TEXT,
    service   TEXT,
    ver       INTEGER,
    request_id TEXT,
    status    TEXT,
    code      TEXT,
    message   TEXT,
    attempts  INTEGER NOT NULL DEFAULT 0,
    feedback  TEXT,
    source    TEXT,
    created   REAL NOT NULL,
    updated   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS activity_buckets (
    bucket    REAL PRIMARY KEY,
    commands  INTEGER NOT NULL DEFAULT 0,
    tasks     INTEGER NOT NULL DEFAULT 0,
    utterances INTEGER NOT NULL DEFAULT 0,
    playback  INTEGER NOT NULL DEFAULT 0
);
-- Phone-pairing invitations. Single-use, short-lived, and every
-- transition is an atomic UPDATE...WHERE state=? so a raced redeem or
-- double-approve can't slip through.
CREATE TABLE IF NOT EXISTS pair_invites (
    invite_id  TEXT PRIMARY KEY,
    device     TEXT,
    state      TEXT NOT NULL,          -- open|pending|approved|consumed|cancelled|expired
    credential TEXT,                   -- one-shot device token, cleared on consume
    created    REAL NOT NULL,
    expires    REAL NOT NULL,
    updated    REAL NOT NULL
);
-- Per-device credentials. Only the token's sha256 VERIFIER is stored —
-- the raw credential crosses the wire exactly once, inside the redeem
-- response. Revoking one device leaves the others connected.
CREATE TABLE IF NOT EXISTS devices (
    device_id  TEXT PRIMARY KEY,
    label      TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    revoked    INTEGER NOT NULL DEFAULT 0,
    created    REAL NOT NULL,
    last_used  REAL
);
-- Quick-launch favorites: the phone marks a phrase/task worth keeping
-- and it renders as its own button. `text` is the raw utterance for
-- task-tier replay; op/title/service carry the resolved command form.
CREATE TABLE IF NOT EXISTS favorites (
    fav_id    TEXT PRIMARY KEY,
    label     TEXT NOT NULL,
    text      TEXT,
    op        TEXT,
    title     TEXT,
    service   TEXT,
    created   REAL NOT NULL
);
"""

_BUCKET_S = 900  # 15-minute activity buckets

# Action-row format version. v1 records the RESOLVED action kind +
# canonical service; rows written before it can't establish what
# action their wording meant (a stored search looked identical to a
# play), so youtube_*/media_* recall and routine evidence require it.
ACTION_VER = 1
_VER_GATED = {"youtube_play", "youtube_search", "media_play",
              "media_search"}

# Route-recall fillers strip ONLY at the edges of the phrase — leading
# "please"/"hey" and trailing "please" are ASR padding. Non-ASCII word
# characters are kept: "猫" and "犬" are different requests.
_LEAD_FILLER = {"please", "thanks", "thank", "hey", "ok", "okay", "um",
                "uh", "just", "would", "could", "can", "you", "will",
                "do", "does", "should"}
# Tail stripping is single-word padding only — "thank"/"you" end too
# many real titles ("I Want to Thank You", "Someone Like You") to be
# treated as padding, and a trailing "thank you" never splits.
_TAIL_FILLER = {"please", "thanks", "ok", "okay", "kindly"}

# Destinations the media/youtube kinds own. Mirrors the SERVICES table
# in agent/intents.py — keep them in sync. A generic recipe (open /
# go_to / search) must never absorb "on youtube" into its argument:
# stored "search for the weather" + new "could you search for Frozen
# on YouTube" once recalled a Google query for "Frozen on YouTube".
# And a generic row that names a destination was mislabeled at write
# time — it can't replay either. Media kinds are exempt: naming the
# destination IS their argument contract.
_DEST_TAIL = re.compile(
    r"\bon\s+(?:youtube|netflix|hulu|twitch|spotify|disney)\b", re.I)
_NON_MEDIA = {"open", "go_to", "search"}

# A negated utterance is never a request to act. Leading drops match the
# phone's own guard; mid-phrase forms catch what it passes through —
# "could you not play X", "please do not pause". The bare words
# "not"/"dont"/"don't" only count after a modal or pronoun so titles
# containing them survive ("play not like us", "play don't stop
# believin", "play dont stop believin").
_NEGATED = re.compile(
    r"^\s*(?:don't|do not|dont|never mind|cancel|stop)\b"
    r"|\b(?:do not|never mind|cancel)\b"
    r"|\b(?:do|does|did|would|could|can|should|please|you|i)\s+"
    r"(?:not|dont|don't)\b",
    re.I)


def negated(phrase: str) -> bool:
    # Typed/pasted input can carry curly apostrophes ASR never emits.
    phrase = phrase.replace("’", "'").replace("‘", "'")
    return bool(_NEGATED.search(phrase))


# media_play recipes carry their canonical service in the `service`
# column — extracting it from the phrase once picked the first
# service-looking word ANYWHERE, including inside the title itself
# ("play Netflix vs the World on Hulu" recalled with service=netflix).


def _scan(phrase: str):
    """Split the phrase into raw words plus (norm, word_index) tokens.
    Punctuation-only words carry no token but keep their slot — an arg
    extracted by word index preserves the raw span, so 'Simon &
    Garfunkel' survives with its ampersand."""
    words = phrase.split()
    toks = [(re.sub(r"[^\w]", "", w.lower()), i)
            for i, w in enumerate(words)]
    return words, [(n, i) for n, i in toks if n and n != "_"]


def _edge_strip(toks: list) -> list:
    toks = list(toks)
    while toks and toks[0][0] in _LEAD_FILLER:
        toks.pop(0)
    while toks and toks[-1][0] in _TAIL_FILLER:
        toks.pop()
    return toks


def _slot(tokens: list, arg: list) -> list:
    """Indices where arg appears contiguously in tokens; empty if the
    stored op can't be located (ASR rewrote it, or filler-stripping
    ate it — 'thank you' is all tail-filler words)."""
    if not arg:
        return []
    n = len(arg)
    return [i for i in range(len(tokens) - n + 1)
            if tokens[i:i + n] == arg]


def _bucket(ts: float) -> float:
    return ts - (ts % _BUCKET_S)


class Ledger:
    def __init__(self, path: str):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.executescript(_SCHEMA)
        cols = {r[1] for r in
                self._conn.execute("PRAGMA table_info(interactions)")}
        if "source" not in cols:
            self._conn.execute(
                "ALTER TABLE interactions ADD COLUMN source TEXT")
        if "service" not in cols:
            self._conn.execute(
                "ALTER TABLE interactions ADD COLUMN service TEXT")
        if "ver" not in cols:
            self._conn.execute(
                "ALTER TABLE interactions ADD COLUMN ver INTEGER")
        cols = {r[1] for r in
                self._conn.execute("PRAGMA table_info(activity_buckets)")}
        if "playback" not in cols:
            self._conn.execute(
                "ALTER TABLE activity_buckets"
                " ADD COLUMN playback INTEGER NOT NULL DEFAULT 0")
        self._conn.commit()
        self._lock = threading.Lock()
        self.sweep_pairing()   # stale invites/devices die at open

    def reserve(self, request_id: str, body: dict) -> str:
        """Atomically claim the id. Returns:
        'new' | 'duplicate' (same body exists) | 'conflict' (id reused, different body)"""
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT body FROM requests WHERE request_id = ?",
                (request_id,)).fetchone()
            if row:
                stored = json.loads(row[0])
                canonical_new = json.dumps(body, sort_keys=True)
                canonical_old = json.dumps(stored, sort_keys=True)
                return "duplicate" if canonical_new == canonical_old else "conflict"
            self._conn.execute(
                "INSERT INTO requests (request_id, body, created, updated)"
                " VALUES (?, ?, ?, ?)",
                (request_id, json.dumps(body), now, now))
            self._conn.commit()
            return "new"

    def finish(self, request_id: str, status: str, code: str = None,
               message: str = None, observed: dict = None):
        with self._lock:
            self._conn.execute(
                "UPDATE requests SET status=?, code=?, message=?, observed=?,"
                " updated=? WHERE request_id=?",
                (status, code, message,
                 json.dumps(observed) if observed else None,
                 time.time(), request_id))
            self._conn.commit()

    def log_utterance(self, login: str, text: str, matched: bool,
                      op: str = None):
        with self._lock:
            self._conn.execute(
                "INSERT INTO utterances (login, text, matched, op, created)"
                " VALUES (?, ?, ?, ?, ?)",
                (login, text[:300], 1 if matched else 0, op, time.time()))
            self._conn.commit()

    # ---- interactions: one outcome row per phone-initiated interaction ----

    def upsert_interaction(self, interaction_id: str, *, phrase: str = None,
                           route: str = None, op: str = None,
                           service: str = None, ver: int = None,
                           request_id: str = None, status: str = None,
                           code: str = None, message: str = None,
                           source: str = None, attempt: bool = False):
        """Idempotent per-stage update of a single interaction row. A retry
        or cmd→task escalation with the same id bumps `attempts` instead of
        creating a second row."""
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO interactions (interaction_id, phrase, route, op,"
                " service, ver, request_id, status, code, message,"
                " attempts, source, created, updated)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(interaction_id) DO UPDATE SET"
                "  phrase=COALESCE(excluded.phrase, phrase),"
                "  route=COALESCE(excluded.route, route),"
                "  op=COALESCE(excluded.op, op),"
                "  service=COALESCE(excluded.service, service),"
                "  ver=COALESCE(excluded.ver, ver),"
                "  request_id=COALESCE(excluded.request_id, request_id),"
                "  status=COALESCE(excluded.status, status),"
                "  code=COALESCE(excluded.code, code),"
                "  message=COALESCE(excluded.message, message),"
                "  source=COALESCE(excluded.source, source),"
                "  attempts=attempts + ?,"
                "  updated=excluded.updated",
                (interaction_id,
                 phrase[:300] if phrase else None, route, op, service,
                 ver, request_id, status, code, message,
                 1 if attempt else 0, source, now, now,
                 1 if attempt else 0))
            self._conn.commit()

    # ---------- pairing invitations + device credentials ----------
    # open --redeem--> pending --approve--> approved --redeem--> consumed
    # open --cancel--> cancelled;  any open/pending row past `expires`
    # reports expired. Every transition is one UPDATE...WHERE state=?
    # — a raced second redeem or double-approve loses atomically.

    def create_invite(self, invite_id: str, ttl_s: float) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO pair_invites (invite_id, state, created,"
                " expires, updated) VALUES (?, 'open', ?, ?, ?)",
                (invite_id, now, now + ttl_s, now))
            self._conn.commit()

    def cancel_invite(self, invite_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pair_invites SET state='cancelled', updated=?"
                " WHERE invite_id=? AND state IN ('open','pending')",
                (time.time(), invite_id))
            self._conn.commit()
            return cur.rowcount > 0

    def _expire(self, invite_id: str) -> None:
        """Terminal state — clears any staged credential with the row.
        Caller holds the lock."""
        self._conn.execute(
            "UPDATE pair_invites SET state='expired', credential=NULL,"
            " updated=? WHERE invite_id=?", (time.time(), invite_id))

    def redeem_invite(self, invite_id: str, device_label: str):
        """Phone side of the dance. open->pending (asks for approval);
        pending stays pending for the SAME device (a different device
        presenting the invite is a conflict — the invite binds to the
        phone that first redeemed); approved->consumed returns the
        one-shot credential, and the deadline applies at collection
        too. Everything else is an explicit dead end."""
        now = time.time()
        dev = device_label[:80]
        with self._lock:
            row = self._conn.execute(
                "SELECT state, device, credential, expires FROM"
                " pair_invites WHERE invite_id=?", (invite_id,)).fetchone()
            if not row:
                return ("unknown", None)
            state, bound_dev, credential, expires = row
            if state in ("open", "pending", "approved") and now > expires:
                self._expire(invite_id)
                self._conn.commit()
                return ("expired", None)
            if state == "open":
                cur = self._conn.execute(
                    "UPDATE pair_invites SET state='pending', device=?,"
                    " updated=? WHERE invite_id=? AND state='open'",
                    (dev, now, invite_id))
                self._conn.commit()
                return ("pending" if cur.rowcount else "expired", None)
            if state == "pending":
                # a second phone scanning the same code can't join the wait
                return ("pending" if dev == bound_dev else "conflict", None)
            if state == "approved":
                if dev != bound_dev:
                    return ("conflict", None)
                cur = self._conn.execute(
                    "UPDATE pair_invites SET state='consumed',"
                    " credential=NULL, updated=? WHERE invite_id=?"
                    " AND state='approved'", (now, invite_id))
                self._conn.commit()
                # the credential crosses the wire exactly once
                return ("approved", credential) if cur.rowcount else \
                    ("consumed", None)
            return (state, None)  # consumed/cancelled/expired

    def pending_invites(self) -> list:
        now = time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT invite_id, device, created, expires FROM"
                " pair_invites WHERE state='pending' AND expires > ?"
                " ORDER BY created", (now,)).fetchall()
            return [{"invite_id": i, "device": d, "created": c,
                     "expires": e} for i, d, c, e in rows]

    def approve_invite(self, invite_id: str, device_id: str,
                       label: str, token: str, token_hash: str) -> bool:
        """Desktop confirms a pending invite: mint the device credential
        and stage it on the invite row for the phone's next poll —
        which must arrive inside the SAME expiry window. Only a row
        still 'pending' AND inside its deadline can be approved."""
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pair_invites SET state='approved', credential=?,"
                " updated=? WHERE invite_id=? AND state='pending'"
                " AND expires > ?",
                (token, now, invite_id, now))
            if not cur.rowcount:
                # approve came too late — mark the deadline crossed
                if self._conn.execute(
                        "SELECT 1 FROM pair_invites WHERE invite_id=?"
                        " AND state='pending'", (invite_id,)).fetchone():
                    self._expire(invite_id)
                self._conn.commit()
                return False
            self._conn.execute(
                "INSERT INTO devices (device_id, label, token_hash,"
                " created) VALUES (?, ?, ?, ?)",
                (device_id, label[:80] or "phone", token_hash, now))
            self._conn.commit()
            return True

    def sweep_pairing(self, device_idle_s: float = 30 * 86400) -> dict:
        """Retire dead rows: expired invites (dropping any staged raw
        credential — it must not sit reusable) and device entries that
        were never used and outlived a month."""
        now = time.time()
        with self._lock:
            expired = self._conn.execute(
                "UPDATE pair_invites SET state='expired', credential=NULL,"
                " updated=? WHERE state IN ('open','pending','approved')"
                " AND expires <= ?", (now, now)).rowcount
            devs = self._conn.execute(
                "DELETE FROM devices WHERE revoked=0 AND last_used IS NULL"
                " AND created <= ?", (now - device_idle_s,)).rowcount
            self._conn.commit()
            return {"expired_invites": expired, "removed_devices": devs}

    def device_for_token_hash(self, token_hash: str):
        """Verifier lookup for auth — a revoked device is nobody."""
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT device_id, label FROM devices"
                " WHERE token_hash=? AND revoked=0",
                (token_hash,)).fetchone()
            if row:
                self._conn.execute(
                    "UPDATE devices SET last_used=? WHERE device_id=?",
                    (now, row[0]))
                self._conn.commit()
                return {"device_id": row[0], "label": row[1]}
            return None

    def devices_list(self) -> list:
        with self._lock:
            return [{"device_id": d, "label": l, "created": c,
                     "last_used": u, "revoked": bool(r)} for d, l, r, c, u
                    in self._conn.execute(
                        "SELECT device_id, label, revoked, created,"
                        " last_used FROM devices ORDER BY created").fetchall()]

    def revoke_device(self, device_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE devices SET revoked=1 WHERE device_id=?",
                (device_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # ---------- favorites (quick-launch phrases/tasks) ----------

    def favorites_list(self) -> list:
        with self._lock:
            return [{"fav_id": f, "label": l, "text": t, "op": o,
                     "title": ti, "service": s, "created": c}
                    for f, l, t, o, ti, s, c in self._conn.execute(
                        "SELECT fav_id, label, text, op, title, service,"
                        " created FROM favorites ORDER BY created").fetchall()]

    def favorite_add(self, fav_id: str, label: str, text: str,
                     op: str, title: str, service: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO favorites"
                " (fav_id, label, text, op, title, service, created)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (fav_id, label[:80], (text or "")[:300] or None,
                 op or None, (title or "")[:200] or None,
                 service or None, time.time()))
            self._conn.commit()

    def favorite_remove(self, fav_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM favorites WHERE fav_id=?", (fav_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def set_feedback(self, interaction_id: str, verdict: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE interactions SET feedback=?, updated=? WHERE"
                " interaction_id=?", (verdict, time.time(), interaction_id))
            if verdict == "wrong" and cur.rowcount:
                # A recalled route that failed poisons its source too —
                # otherwise one bad recipe keeps resurfacing for a week.
                self._conn.execute(
                    "UPDATE interactions SET feedback='wrong', updated=?"
                    " WHERE interaction_id=(SELECT source FROM interactions"
                    " WHERE interaction_id=?)",
                    (time.time(), interaction_id))
            self._conn.commit()
            return cur.rowcount > 0

    def match_route(self, phrase: str, limit: int = 200):
        """Recall a past task's resolved recipe for this request.

        Replaying the stored `op` verbatim is unsafe — normalization
        exists to collapse arg differences ("c++"/"c#" strip to the
        same token; "thank you"/"you" both edge-strip away), so any
        fuzzy match smuggles the OLD title into the NEW request.

        Instead recall reuses only the operation: the stored op must
        sit as a contiguous slot inside the stored phrase. The rest —
        the command frame — must match the new utterance exactly
        (edge-filler tolerant); the recipe then runs with the argument
        extracted from the NEW words. An exact repeat (normalized) of
        the whole phrase still replays the stored op — identical words
        carry identical args. Anything else falls to the model router,
        which parses the current utterance itself.
        """
        if negated(phrase):
            return None
        # A redacted phrase has no argument to trust — '[url]' makes
        # every URL-bearing request identical. Stored rows carrying the
        # same markers are skipped below.
        if "[" in phrase:
            return None
        new_words, new_toks = _scan(phrase)
        if not new_toks:
            return None
        # Verbatim = whitespace and case only — a repeat replays the
        # stored op. Punctuation stays significant: 'c++' != 'c#'.
        new_verbatim = " ".join(phrase.lower().split())
        new_core = _edge_strip(new_toks)
        new_core_norm = [n for n, _ in new_core]
        with self._lock:
            rows = self._conn.execute(
                "SELECT interaction_id, phrase, route, op, service, ver"
                " FROM interactions"
                " WHERE status='ok' AND (feedback IS NULL OR feedback != 'wrong')"
                " AND route LIKE 'task:%:%' AND phrase IS NOT NULL"
                " ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
        for iid, phr, route, op, svc, ver in rows:
            parts = route.split(":")
            if len(parts) != 3 or not op or "[" in phr:
                continue
            if parts[2] in ("media_play", "media_search") and not svc:
                continue  # pre-service-column row — can't verify it
            if parts[2] in _NON_MEDIA and _DEST_TAIL.search(phr):
                continue  # mislabeled row — a destination belongs to a media_* kind
            if parts[2] in _VER_GATED and not ver:
                # Written before the action-version column — the old
                # wording can't establish search-vs-play, so the row
                # never recalls. History is preserved; the first new
                # request just classifies fresh and writes a v1 row.
                continue
            param = "q" if parts[2] in ("youtube_play", "youtube_search",
                                        "search", "media_play",
                                        "media_search") else "thing"
            st = [n for n, _ in _edge_strip(_scan(phr)[1])]
            onorm = [n for n, _ in _scan(op)[1]]
            slots = _slot(st, onorm)
            if " ".join(phr.lower().split()) == new_verbatim:
                hit = {"kind": parts[2], param: op, "src": iid}
                if parts[2] in ("media_play", "media_search"):
                    hit["service"] = svc
                return hit
            if len(slots) != 1:
                continue
            i = slots[0]
            pre, suf = st[:i], st[i + len(onorm):]
            if not pre and not suf:
                continue  # no frame — the whole stored phrase was arg
            mid = len(new_core_norm) - len(pre) - len(suf)
            if (mid < 1 or new_core_norm[:len(pre)] != pre
                    or (suf and new_core_norm[-len(suf):] != suf)):
                continue
            # Raw span by word index — punctuation-only words that
            # dropped out of the token stream stay in the argument.
            w0 = new_core[len(pre)][1]
            w1 = new_core[len(pre) + mid - 1][1]
            arg = " ".join(new_words[w0:w1 + 1])
            if parts[2] in _NON_MEDIA and _DEST_TAIL.search(arg):
                continue  # the generic recipe absorbed the destination
            hit = {"kind": parts[2], param: arg, "src": iid}
            if parts[2] in ("media_play", "media_search"):
                hit["service"] = svc
            return hit
        return None

    def purge_phrases(self):
        """Utterance logging was opted out after data accumulated —
        strip every stored phrase, task ops/messages (free-form text
        that can echo the transcript), and the raw utterance log.
        Counts, routes and statuses stay; the wording does not. Command
        rows keep op and message — they're enum/template values."""
        with self._lock:
            self._conn.execute(
                "UPDATE interactions SET phrase=NULL"
                " WHERE phrase IS NOT NULL")
            self._conn.execute(
                "UPDATE interactions SET op=NULL, message=NULL"
                " WHERE route LIKE 'task%'")
            self._conn.execute("DELETE FROM utterances")
            self._conn.commit()

    def interactions_since(self, seconds: float):
        with self._lock:
            rows = self._conn.execute(
                "SELECT interaction_id, phrase, route, op, service, ver,"
                " status, code, message, attempts, feedback, created"
                " FROM interactions"
                " WHERE created > ? ORDER BY created",
                (time.time() - seconds,)).fetchall()
        return [dict(zip(("interaction_id", "phrase", "route", "op",
                          "service", "ver", "status", "code", "message",
                          "attempts", "feedback", "created"), r))
                for r in rows]

    def last_activity_ts(self) -> float:
        """Latest command/task activity — utterance logging alone is passive."""
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(created) FROM requests").fetchone()
            return row[0] or 0.0

    # ---- 15-minute activity buckets (14-day rolling) ----

    def bump_activity(self, kind: str):
        col = {"command": "commands", "task": "tasks",
               "utterance": "utterances", "playback": "playback"}.get(kind)
        if not col:
            return
        with self._lock:
            self._conn.execute(
                f"INSERT INTO activity_buckets (bucket, {col}) VALUES (?, 1)"
                f" ON CONFLICT(bucket) DO UPDATE SET {col}={col}+1",
                (_bucket(time.time()),))
            self._conn.commit()

    def activity_buckets(self, days: int = 14):
        with self._lock:
            rows = self._conn.execute(
                "SELECT bucket, commands, tasks, utterances, playback FROM"
                " activity_buckets WHERE bucket > ? ORDER BY bucket",
                (time.time() - days * 86400,)).fetchall()
        return [{"bucket": r[0], "commands": r[1], "tasks": r[2],
                 "utterances": r[3], "playback": r[4]} for r in rows]

    def recent_utterances(self, limit: int = 200):
        with self._lock:
            rows = self._conn.execute(
                "SELECT login, text, matched, op, created FROM utterances"
                " ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"login": r[0], "text": r[1], "matched": bool(r[2]),
                 "op": r[3], "created": r[4]} for r in rows]

    def lookup(self, request_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT body, status, code, message, observed FROM requests"
                " WHERE request_id = ?", (request_id,)).fetchone()
        if not row:
            return None
        body, status, code, message, observed = row
        return {
            "request": json.loads(body),
            "status": status, "code": code, "message": message,
            "observed": json.loads(observed) if observed else None}

    def prune(self, max_age_s: float = 86400,
              utterance_max_age_s: float = None,
              interaction_max_age_s: float = None,
              bucket_max_age_s: float = 14 * 86400):
        age = max_age_s if utterance_max_age_s is None \
            else utterance_max_age_s
        iage = max_age_s if interaction_max_age_s is None \
            else interaction_max_age_s
        with self._lock:
            self._conn.execute("DELETE FROM requests WHERE created < ?",
                               (time.time() - max_age_s,))
            self._conn.execute("DELETE FROM utterances WHERE created < ?",
                               (time.time() - age,))
            self._conn.execute("DELETE FROM interactions WHERE created < ?",
                               (time.time() - iage,))
            self._conn.execute("DELETE FROM activity_buckets WHERE bucket < ?",
                               (time.time() - bucket_max_age_s,))
            self._conn.commit()
