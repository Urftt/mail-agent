"""SQLite-backed memory: decision log, sender reputation, user corrections,
the destructive-action review queue, and incremental-run state.

Corrections are the strongest signal: a per-sender category set by the user
that overrides whatever the model says, forever (until re-corrected).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .models import Category, Classification, EmailMessage

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    message_id TEXT,
    folder TEXT,
    uid INTEGER,
    sender TEXT,
    subject TEXT,
    category TEXT,
    urgent INTEGER,
    confidence REAL,
    reason TEXT,
    source TEXT,
    actions TEXT
);
CREATE TABLE IF NOT EXISTS senders (
    sender TEXT PRIMARY KEY,
    seen INTEGER NOT NULL DEFAULT 0,
    counts TEXT NOT NULL DEFAULT '{}',
    approved_actions INTEGER NOT NULL DEFAULT 0,
    rejected_actions INTEGER NOT NULL DEFAULT 0,
    last_seen TEXT
);
CREATE TABLE IF NOT EXISTS corrections (
    sender TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    note TEXT,
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS action_queue (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    message_id TEXT,
    folder TEXT,
    uid INTEGER,
    sender TEXT,
    subject TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    resolved_ts TEXT
);
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class SenderStats:
    sender: str
    seen: int
    counts: dict[str, int]
    approved_actions: int
    rejected_actions: int


@dataclass
class QueuedAction:
    id: int
    ts: str
    kind: str
    message_id: str
    folder: str
    uid: int
    sender: str
    subject: str
    payload: dict
    status: str


class Memory:
    def __init__(self, db_path: Path | str):
        if isinstance(db_path, Path):
            db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(db_path)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    # -- corrections ---------------------------------------------------------

    def correction_for(self, sender: str) -> Category | None:
        row = self._db.execute(
            "SELECT category FROM corrections WHERE sender = ?", (sender.lower(),)
        ).fetchone()
        return Category(row["category"]) if row else None

    def set_correction(self, sender: str, category: Category, note: str = "") -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO corrections (sender, category, note, ts) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(sender) DO UPDATE SET category = excluded.category, "
                "note = excluded.note, ts = excluded.ts",
                (sender.lower(), category.value, note, _now()),
            )

    # -- sender reputation ---------------------------------------------------

    def sender_stats(self, sender: str) -> SenderStats:
        row = self._db.execute(
            "SELECT * FROM senders WHERE sender = ?", (sender.lower(),)
        ).fetchone()
        if row is None:
            return SenderStats(sender.lower(), 0, {}, 0, 0)
        return SenderStats(
            sender=row["sender"],
            seen=row["seen"],
            counts=json.loads(row["counts"]),
            approved_actions=row["approved_actions"],
            rejected_actions=row["rejected_actions"],
        )

    def record_sighting(self, sender: str, category: Category) -> None:
        stats = self.sender_stats(sender)
        stats.counts[category.value] = stats.counts.get(category.value, 0) + 1
        with self._db:
            self._db.execute(
                "INSERT INTO senders (sender, seen, counts, last_seen) VALUES (?, 1, ?, ?) "
                "ON CONFLICT(sender) DO UPDATE SET seen = seen + 1, "
                "counts = excluded.counts, last_seen = excluded.last_seen",
                (sender.lower(), json.dumps(stats.counts), _now()),
            )

    def record_review(self, sender: str, approved: bool) -> None:
        col = "approved_actions" if approved else "rejected_actions"
        with self._db:
            self._db.execute(
                f"INSERT INTO senders (sender, {col}) VALUES (?, 1) "
                f"ON CONFLICT(sender) DO UPDATE SET {col} = {col} + 1",
                (sender.lower(),),
            )

    # -- decision log --------------------------------------------------------

    def log_decision(
        self, msg: EmailMessage, cls: Classification, action_kinds: list[str]
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO decisions (ts, message_id, folder, uid, sender, subject, "
                "category, urgent, confidence, reason, source, actions) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _now(),
                    msg.message_id,
                    msg.folder,
                    msg.uid,
                    msg.sender,
                    msg.subject,
                    cls.category.value,
                    int(cls.urgent),
                    cls.confidence,
                    cls.reason,
                    cls.source,
                    json.dumps(action_kinds),
                ),
            )

    # -- review queue --------------------------------------------------------

    def enqueue(self, kind: str, msg: EmailMessage, payload: dict | None = None) -> int | None:
        """Queue a destructive intent. Returns the new id, or None if an
        identical intent is already pending (re-triaging must not re-queue)."""
        row = self._db.execute(
            "SELECT id FROM action_queue WHERE kind = ? AND message_id = ? AND status = 'pending'",
            (kind, msg.message_id),
        ).fetchone()
        if row and msg.message_id:
            return None
        with self._db:
            cur = self._db.execute(
                "INSERT INTO action_queue (ts, kind, message_id, folder, uid, sender, subject, payload) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _now(),
                    kind,
                    msg.message_id,
                    msg.folder,
                    msg.uid,
                    msg.sender.lower(),
                    msg.subject,
                    json.dumps(payload or {}),
                ),
            )
            return cur.lastrowid

    def pending_actions(self) -> list[QueuedAction]:
        rows = self._db.execute(
            "SELECT * FROM action_queue WHERE status = 'pending' ORDER BY id"
        ).fetchall()
        return [self._to_queued(r) for r in rows]

    def get_action(self, action_id: int) -> QueuedAction | None:
        row = self._db.execute(
            "SELECT * FROM action_queue WHERE id = ?", (action_id,)
        ).fetchone()
        return self._to_queued(row) if row else None

    def resolve_action(self, action_id: int, status: str) -> None:
        with self._db:
            self._db.execute(
                "UPDATE action_queue SET status = ?, resolved_ts = ? WHERE id = ?",
                (status, _now(), action_id),
            )

    @staticmethod
    def _to_queued(row: sqlite3.Row) -> QueuedAction:
        return QueuedAction(
            id=row["id"],
            ts=row["ts"],
            kind=row["kind"],
            message_id=row["message_id"] or "",
            folder=row["folder"] or "",
            uid=row["uid"] or 0,
            sender=row["sender"] or "",
            subject=row["subject"] or "",
            payload=json.loads(row["payload"]),
            status=row["status"],
        )

    def pending_for_sender(self, sender: str) -> list[QueuedAction]:
        rows = self._db.execute(
            "SELECT * FROM action_queue WHERE status = 'pending' AND sender = ? ORDER BY id",
            (sender.lower(),),
        ).fetchall()
        return [self._to_queued(r) for r in rows]

    def recent_decisions(self, limit: int = 50, category: str | None = None) -> list[dict]:
        """Latest decision per message (a message re-triaged by overlapping
        --recent runs shows only its newest verdict)."""
        query = (
            "SELECT * FROM decisions WHERE id IN "
            "(SELECT MAX(id) FROM decisions GROUP BY COALESCE(NULLIF(message_id, ''), id))"
        )
        args: list = []
        if category:
            query += " AND category = ?"
            args.append(category)
        query += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self._db.execute(query, args).fetchall()]

    # -- incremental state ---------------------------------------------------

    def last_uid(self, folder: str) -> int:
        row = self._db.execute(
            "SELECT value FROM state WHERE key = ?", (f"last_uid:{folder}",)
        ).fetchone()
        return int(row["value"]) if row else 0

    def set_last_uid(self, folder: str, uid: int) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (f"last_uid:{folder}", str(uid)),
            )

    # -- reporting -----------------------------------------------------------

    def stats(self) -> dict:
        counts = {
            r["category"]: r["n"]
            for r in self._db.execute(
                "SELECT category, COUNT(*) AS n FROM decisions GROUP BY category"
            )
        }
        queue = {
            r["status"]: r["n"]
            for r in self._db.execute(
                "SELECT status, COUNT(*) AS n FROM action_queue GROUP BY status"
            )
        }
        senders = self._db.execute("SELECT COUNT(*) AS n FROM senders").fetchone()["n"]
        corrections = self._db.execute("SELECT COUNT(*) AS n FROM corrections").fetchone()["n"]
        return {
            "decisions_by_category": counts,
            "queue_by_status": queue,
            "known_senders": senders,
            "corrections": corrections,
        }
