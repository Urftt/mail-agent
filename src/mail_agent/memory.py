"""SQLite-backed memory for the triage agent.

Three things live here:
- decisions: an append-only log of every triage judgment + intended actions.
- senders: running reputation per sender (how their mail is usually categorized),
  plus an optional user correction that overrides the model.
- state: small key/value store (e.g. last processed UID per folder).

This is the POC store; it may later sync into the user's Open Brain.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

DEFAULT_DB = Path("data/mail_agent.sqlite")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    folder      TEXT NOT NULL,
    uid         INTEGER NOT NULL,
    from_addr   TEXT,
    from_name   TEXT,
    subject     TEXT,
    category    TEXT,
    importance  TEXT,
    unsubscribe INTEGER,
    reason      TEXT,
    actions     TEXT,          -- json list of intended actions
    executed    INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS senders (
    from_addr   TEXT PRIMARY KEY,
    from_name   TEXT,
    first_seen  TEXT,
    last_seen   TEXT,
    seen        INTEGER DEFAULT 0,
    counts      TEXT,           -- json {category: count}
    last_category TEXT,
    corrected_category TEXT     -- user override; wins over the model
);
CREATE TABLE IF NOT EXISTS state (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


@dataclass
class SenderReputation:
    from_addr: str
    seen: int
    counts: dict[str, int]
    last_category: str | None
    corrected_category: str | None

    @property
    def dominant_category(self) -> str | None:
        if not self.counts:
            return None
        return max(self.counts, key=lambda k: self.counts[k])

    def hint(self) -> str | None:
        """A short natural-language note to feed the classifier as memory."""
        if self.corrected_category:
            return (
                f"The user has explicitly marked mail from this sender as "
                f"'{self.corrected_category}'. Strongly prefer that category."
            )
        if self.seen >= 2 and self.dominant_category:
            n = self.counts[self.dominant_category]
            return (
                f"You have previously categorized {n} of {self.seen} emails from "
                f"this sender as '{self.dominant_category}'."
            )
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect(db_path: Path | str = DEFAULT_DB) -> Iterator[sqlite3.Connection]:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(_SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_sender(conn: sqlite3.Connection, from_addr: str) -> SenderReputation | None:
    row = conn.execute(
        "SELECT * FROM senders WHERE from_addr = ?", (from_addr.lower(),)
    ).fetchone()
    if row is None:
        return None
    return SenderReputation(
        from_addr=row["from_addr"],
        seen=row["seen"],
        counts=json.loads(row["counts"] or "{}"),
        last_category=row["last_category"],
        corrected_category=row["corrected_category"],
    )


def update_sender(
    conn: sqlite3.Connection, from_addr: str, from_name: str, category: str
) -> None:
    """Record that one more email from this sender was categorized `category`."""
    addr = from_addr.lower()
    existing = get_sender(conn, addr)
    counts = Counter(existing.counts if existing else {})
    counts[category] += 1
    now = _now()
    if existing:
        conn.execute(
            "UPDATE senders SET from_name=?, last_seen=?, seen=seen+1, counts=?, "
            "last_category=? WHERE from_addr=?",
            (from_name, now, json.dumps(dict(counts)), category, addr),
        )
    else:
        conn.execute(
            "INSERT INTO senders (from_addr, from_name, first_seen, last_seen, seen, "
            "counts, last_category) VALUES (?,?,?,?,?,?,?)",
            (addr, from_name, now, now, 1, json.dumps(dict(counts)), category),
        )


def apply_correction(conn: sqlite3.Connection, from_addr: str, category: str) -> None:
    """User override: future mail from this sender prefers `category`."""
    addr = from_addr.lower()
    if get_sender(conn, addr) is None:
        now = _now()
        conn.execute(
            "INSERT INTO senders (from_addr, first_seen, last_seen, seen, counts, "
            "corrected_category) VALUES (?,?,?,0,'{}',?)",
            (addr, now, now, category),
        )
    else:
        conn.execute(
            "UPDATE senders SET corrected_category=? WHERE from_addr=?", (category, addr)
        )


def record_decision(
    conn: sqlite3.Connection,
    *,
    folder: str,
    uid: int,
    from_addr: str,
    from_name: str,
    subject: str,
    category: str,
    importance: str,
    unsubscribe: bool,
    reason: str,
    actions: list[dict],
    executed: bool = False,
) -> None:
    conn.execute(
        "INSERT INTO decisions (ts, folder, uid, from_addr, from_name, subject, "
        "category, importance, unsubscribe, reason, actions, executed) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            _now(),
            folder,
            uid,
            from_addr,
            from_name,
            subject,
            category,
            importance,
            int(unsubscribe),
            reason,
            json.dumps(actions),
            int(executed),
        ),
    )


def get_state(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO state (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
