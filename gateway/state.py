"""Exclusive control of one desktop window, with durable send intent."""
import fcntl
import os
import re
import sqlite3
import stat
import time
import uuid
from contextlib import contextmanager, closing
from pathlib import Path

from .core import ChatError, digest, encode

ROOT = Path.home() / "Library/Application Support/GeminiDesktopGateway"


def session_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", value):
        raise ChatError("invalid_session")
    return value


class Journal:
    def __init__(self, db):
        self.db = db
        db.row_factory = sqlite3.Row
        db.executescript("""
        PRAGMA secure_delete=ON;
        CREATE TABLE IF NOT EXISTS turns (
          seq INTEGER PRIMARY KEY, session TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS conversation ON turns(session,seq);
        CREATE TABLE IF NOT EXISTS pending (
          slot INTEGER PRIMARY KEY CHECK(slot=1), id TEXT NOT NULL, fingerprint TEXT NOT NULL,
          dedup TEXT, model TEXT NOT NULL, retried INTEGER NOT NULL, started INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS completed (dedup TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);
        """)

    def history(self, name, budget=32768):
        rows = self.db.execute("SELECT question, answer FROM turns WHERE session=? ORDER BY seq DESC LIMIT 8",
                               (session_name(name),))
        turns = []
        for question, answer in rows:
            turn = {"user": question, "assistant": answer}
            budget -= len(encode(turn).encode()) + 1
            if budget < 0:
                break
            turns.append(turn)
        return turns[::-1]

    def sessions(self):
        return [dict(row) for row in self.db.execute(
            "SELECT session, count(*) AS turns FROM turns GROUP BY session ORDER BY session")]

    def forget(self, name):
        if self.pending():
            raise ChatError("other_request_pending")
        with self.db:
            return self.db.execute("DELETE FROM turns WHERE session=?", (session_name(name),)).rowcount

    def pending(self):
        row = self.db.execute("SELECT * FROM pending").fetchone()
        return dict(row) if row else None

    def request(self, fingerprint, key):
        dedup = digest(key) if key else None
        if dedup:
            old = self.db.execute("SELECT fingerprint FROM completed WHERE dedup=?", (dedup,)).fetchone()
            if old:
                raise ChatError("already_completed" if old[0] == fingerprint else "key_conflict")
        row = self.pending()
        if row:
            if row["fingerprint"] != fingerprint or row["dedup"] != dedup:
                raise ChatError("other_request_pending")
            return row
        return dict(id=uuid.uuid4().hex, fingerprint=fingerprint, dedup=dedup,
                    model=None, retried=0, started=int(time.time()))

    def mark(self, req, model, retry=False):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO pending VALUES(1,?,?,?,?,?,?)",
                            (req["id"], req["fingerprint"], req["dedup"], model, int(retry), req["started"]))
        req.update(model=model, retried=int(retry))

    def clear(self, rid):
        with self.db:
            if self.db.execute("DELETE FROM pending WHERE id=?", (rid,)).rowcount != 1:
                raise ChatError("pending_id_mismatch")

    def complete(self, req):
        with self.db:
            if self.db.execute("DELETE FROM pending WHERE id=?", (req["id"],)).rowcount != 1:
                raise ChatError("pending_id_mismatch")
            if "turn" in req:
                name, question, answer = req["turn"]
                self.db.execute("INSERT INTO turns(session, question, answer) VALUES(?,?,?)",
                                (session_name(name), question, answer))
                self.db.execute("DELETE FROM turns WHERE session=? AND seq NOT IN "
                                "(SELECT seq FROM turns WHERE session=? ORDER BY seq DESC LIMIT 8)", (name, name))
            if req["dedup"]:
                self.db.execute("INSERT INTO completed VALUES(?,?)", (req["dedup"], req["fingerprint"]))


def private_directory(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    meta = root.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise ChatError("unsafe_state_directory")


@contextmanager
def locked(wait, root=ROOT):
    private_directory(root)
    fd = os.open(root / "window.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ChatError("queue_timeout")
                time.sleep(.1)
        path = root / "state.sqlite"
        if path.is_symlink():
            raise ChatError("unsafe_state_directory")
        with closing(sqlite3.connect(str(path))) as db:
            yield Journal(db)
    finally:
        os.close(fd)
