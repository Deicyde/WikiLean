"""Local queue and audit trail. No prompts, article text, or credentials."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import sqlite3
import time
from pathlib import Path


def directory() -> Path:
    root = os.getenv("XDG_STATE_HOME", "")
    return (Path(root) if root.startswith("/") else Path.home() / ".local/state") / "wikilean-agent"


def private(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise RuntimeError("The worker needs a private, user-owned state directory.")
    path.chmod(0o700)


@contextlib.contextmanager
def exclusive(root: Path):
    private(root)
    with (root / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another WikiLean agent is running with this state directory.") from None
        yield


class State:
    def __init__(self, root: Path, *, preview=False):
        self.root = root
        db = root / "worker.sqlite3"
        if preview:
            self.conn = sqlite3.connect(":memory:")
            if db.exists():
                with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as disk:
                    disk.backup(self.conn)
        else:
            private(root)
            self.conn = sqlite3.connect(db)
            db.chmod(0o600)
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS done (key TEXT PRIMARY KEY, outcome TEXT NOT NULL, updated INTEGER);
            CREATE TABLE IF NOT EXISTS events (time INTEGER, data TEXT NOT NULL);
        """)

    def get(self, key, default=None):
        row = self.conn.execute("SELECT data FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value)))

    def seen(self, key):
        return bool(self.conn.execute("SELECT 1 FROM done WHERE key=?", (key,)).fetchone())

    def mark(self, key, outcome):
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO done VALUES(?,?,?)", (key, outcome, int(time.time())))

    def unmark(self, key):
        with self.conn:
            self.conn.execute("DELETE FROM done WHERE key=?", (key,))

    def record(self, **data):
        with self.conn:
            self.conn.execute("INSERT INTO events VALUES(?,?)", (int(time.time()), json.dumps(data)))

    def recent(self, count=10):
        for ts, data in self.conn.execute("SELECT time,data FROM events ORDER BY rowid DESC LIMIT ?", (count,)):
            yield {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)), **json.loads(data)}

    def close(self):
        self.conn.close()
