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
    utterances INTEGER NOT NULL DEFAULT 0
);
"""

_BUCKET_S = 900  # 15-minute activity buckets

# Route-recall filler set: words ASR inserts/drops freely. Content words
# — including articles and query terms — stay: they are what keeps
# "play cats on youtube" from recalling "play dogs on youtube".
_FILLER = {"please", "thanks", "thank", "hey", "ok", "okay", "just",
           "um", "uh", "up", "would", "could"}

_RECALL_MIN_JACCARD = 0.8


def _words(phrase: str) -> set:
    return {w for w in re.sub(r"[^a-z0-9 ]", " ", phrase.lower()).split()
            if w not in _FILLER}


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
        self._conn.commit()
        self._lock = threading.Lock()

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
                           request_id: str = None, status: str = None,
                           code: str = None, message: str = None,
                           source: str = None,
                           attempt: bool = False):
        """Idempotent per-stage update of a single interaction row. A retry
        or cmd→task escalation with the same id bumps `attempts` instead of
        creating a second row."""
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO interactions (interaction_id, phrase, route, op,"
                " request_id, status, code, message, attempts, source,"
                " created, updated)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(interaction_id) DO UPDATE SET"
                "  phrase=COALESCE(excluded.phrase, phrase),"
                "  route=COALESCE(excluded.route, route),"
                "  op=COALESCE(excluded.op, op),"
                "  request_id=COALESCE(excluded.request_id, request_id),"
                "  status=COALESCE(excluded.status, status),"
                "  code=COALESCE(excluded.code, code),"
                "  message=COALESCE(excluded.message, message),"
                "  source=COALESCE(excluded.source, source),"
                "  attempts=attempts + ?,"
                "  updated=excluded.updated",
                (interaction_id,
                 phrase[:300] if phrase else None, route, op, request_id,
                 status, code, message, 1 if attempt else 0, source,
                 now, now, 1 if attempt else 0))
            self._conn.commit()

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
        """Recall a past task's resolved recipe for a similar phrase.
        Only rows a deterministic route succeeded on and no feedback
        condemned are templates; similarity is a Jaccard over content
        words, tight enough that the variable slot (the query/title)
        must itself match."""
        target = _words(phrase)
        if not target:
            return None
        with self._lock:
            rows = self._conn.execute(
                "SELECT interaction_id, phrase, route, op FROM interactions"
                " WHERE status='ok' AND (feedback IS NULL OR feedback != 'wrong')"
                " AND route LIKE 'task:%:%' AND phrase IS NOT NULL"
                " ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
        best, best_score = None, 0.0
        for iid, phr, route, op in rows:
            words = _words(phr)
            if not words:
                continue
            score = len(target & words) / len(target | words)
            if score >= _RECALL_MIN_JACCARD and score > best_score:
                parts = route.split(":")
                if len(parts) == 3 and op:
                    param = "q" if parts[2] in ("youtube_play", "search") \
                        else "thing"
                    best, best_score = (
                        {"kind": parts[2], param: op, "src": iid}), score
        return best

    def interactions_since(self, seconds: float):
        with self._lock:
            rows = self._conn.execute(
                "SELECT interaction_id, phrase, route, op, status, code,"
                " message, attempts, feedback, created FROM interactions"
                " WHERE created > ? ORDER BY created",
                (time.time() - seconds,)).fetchall()
        return [dict(zip(("interaction_id", "phrase", "route", "op", "status",
                          "code", "message", "attempts", "feedback",
                          "created"), r)) for r in rows]

    def last_activity_ts(self) -> float:
        """Latest command/task activity — utterance logging alone is passive."""
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(created) FROM requests").fetchone()
            return row[0] or 0.0

    # ---- 15-minute activity buckets (14-day rolling) ----

    def bump_activity(self, kind: str):
        col = {"command": "commands", "task": "tasks",
               "utterance": "utterances"}.get(kind)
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
                "SELECT bucket, commands, tasks, utterances FROM"
                " activity_buckets WHERE bucket > ? ORDER BY bucket",
                (time.time() - days * 86400,)).fetchall()
        return [{"bucket": r[0], "commands": r[1], "tasks": r[2],
                 "utterances": r[3]} for r in rows]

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
