"""SQLite request ledger: atomic reserve, replay-safe results, 24h retention."""
import json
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
"""


class Ledger:
    def __init__(self, path: str):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.executescript(_SCHEMA)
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
              utterance_max_age_s: float = None):
        age = max_age_s if utterance_max_age_s is None \
            else utterance_max_age_s
        with self._lock:
            self._conn.execute("DELETE FROM requests WHERE created < ?",
                               (time.time() - max_age_s,))
            self._conn.execute("DELETE FROM utterances WHERE created < ?",
                               (time.time() - age,))
            self._conn.commit()
