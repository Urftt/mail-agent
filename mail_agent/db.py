from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mail_agent.models import Category, Classification, MailMessage
from mail_agent.rules import RoutingRule


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mailbox TEXT NOT NULL,
    external_uid TEXT NOT NULL,
    internet_message_id TEXT NOT NULL DEFAULT '',
    thread_key TEXT NOT NULL,
    sender_email TEXT NOT NULL,
    sender_name TEXT NOT NULL DEFAULT '',
    recipients_json TEXT NOT NULL DEFAULT '[]',
    subject TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL DEFAULT '',
    body_preview TEXT NOT NULL DEFAULT '',
    body_hash TEXT NOT NULL,
    headers_json TEXT NOT NULL DEFAULT '{}',
    category TEXT NOT NULL,
    confidence REAL NOT NULL,
    rationale TEXT NOT NULL,
    destination TEXT NOT NULL,
    classifier_source TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(mailbox, external_uid)
);

CREATE INDEX IF NOT EXISTS idx_messages_thread_key ON messages(thread_key);
CREATE INDEX IF NOT EXISTS idx_messages_sender_email ON messages(sender_email);
CREATE INDEX IF NOT EXISTS idx_messages_category ON messages(category);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    destination TEXT,
    reason TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_decisions_message_id ON decisions(message_id);
CREATE INDEX IF NOT EXISTS idx_decisions_created_at ON decisions(created_at);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    correct_category TEXT NOT NULL,
    correct_destination TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS routing_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    field TEXT NOT NULL,
    pattern TEXT NOT NULL,
    category TEXT,
    destination TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(Path(path).expanduser()) if str(path) != ":memory:" else ":memory:"
        if self.path != ":memory:":
            parent = Path(self.path).parent
            parent_was_missing = not parent.exists()
            parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            if parent_was_missing:
                os.chmod(parent, 0o700)
        self.connection = sqlite3.connect(self.path)
        if self.path != ":memory:":
            os.chmod(self.path, 0o600)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA busy_timeout = 5000")
        if self.path != ":memory:":
            self.connection.execute("PRAGMA journal_mode = WAL")
            self.connection.execute("PRAGMA synchronous = NORMAL")
        self.initialize()

    def initialize(self) -> None:
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def save_message(self, message: MailMessage, classification: Classification) -> int:
        timestamp = _now()
        values = (
            message.mailbox,
            message.uid,
            message.message_id,
            message.thread_key,
            message.sender_email,
            message.sender_name,
            json.dumps(message.recipients, ensure_ascii=False),
            message.subject,
            message.received_at,
            message.preview,
            message.body_hash,
            json.dumps(message.headers, ensure_ascii=False, sort_keys=True),
            classification.category.value,
            classification.confidence,
            classification.rationale,
            classification.destination,
            classification.source,
            timestamp,
            timestamp,
        )
        self.connection.execute(
            """
            INSERT INTO messages (
                mailbox, external_uid, internet_message_id, thread_key,
                sender_email, sender_name, recipients_json, subject, received_at,
                body_preview, body_hash, headers_json, category, confidence,
                rationale, destination, classifier_source, ingested_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(mailbox, external_uid) DO UPDATE SET
                internet_message_id = excluded.internet_message_id,
                thread_key = excluded.thread_key,
                sender_email = excluded.sender_email,
                sender_name = excluded.sender_name,
                recipients_json = excluded.recipients_json,
                subject = excluded.subject,
                received_at = excluded.received_at,
                body_preview = excluded.body_preview,
                body_hash = excluded.body_hash,
                headers_json = excluded.headers_json,
                category = excluded.category,
                confidence = excluded.confidence,
                rationale = excluded.rationale,
                destination = excluded.destination,
                classifier_source = excluded.classifier_source,
                updated_at = excluded.updated_at
            """,
            values,
        )
        row = self.connection.execute(
            "SELECT id FROM messages WHERE mailbox = ? AND external_uid = ?",
            (message.mailbox, message.uid),
        ).fetchone()
        self.connection.commit()
        if row is None:
            raise RuntimeError("failed to persist message")
        return int(row["id"])

    def record_decision(
        self,
        *,
        message_id: int,
        action: str,
        status: str,
        reason: str,
        destination: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        cursor = self.connection.execute(
            """
            INSERT INTO decisions (
                message_id, action, status, destination, reason,
                metadata_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                action,
                status,
                destination,
                reason,
                json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True),
                _now(),
            ),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def update_decision(self, decision_id: int, *, status: str, reason: str) -> None:
        cursor = self.connection.execute(
            "UPDATE decisions SET status = ?, reason = ? WHERE id = ?",
            (status, reason, decision_id),
        )
        if cursor.rowcount != 1:
            self.connection.rollback()
            raise RuntimeError(f"decision {decision_id} does not exist")
        self.connection.commit()

    def add_feedback(
        self,
        *,
        message_id: int,
        correct_category: Category,
        correct_destination: str,
        note: str = "",
    ) -> int:
        cursor = self.connection.execute(
            """
            INSERT INTO feedback (
                message_id, correct_category, correct_destination, note, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (message_id, correct_category.value, correct_destination, note, _now()),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def add_rule(self, rule: RoutingRule) -> int:
        timestamp = _now()
        cursor = self.connection.execute(
            """
            INSERT INTO routing_rules (
                name, field, pattern, category, destination, priority,
                enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rule.name,
                rule.field,
                rule.pattern,
                rule.category.value if rule.category else None,
                rule.destination,
                rule.priority,
                int(rule.enabled),
                timestamp,
                timestamp,
            ),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def load_rules(self) -> list[RoutingRule]:
        rows = self.connection.execute(
            "SELECT * FROM routing_rules WHERE enabled = 1 ORDER BY priority, name"
        ).fetchall()
        return [
            RoutingRule(
                rule_id=int(row["id"]),
                name=str(row["name"]),
                field=str(row["field"]),
                pattern=str(row["pattern"]),
                category=Category(row["category"]) if row["category"] else None,
                destination=str(row["destination"]),
                priority=int(row["priority"]),
                enabled=bool(row["enabled"]),
            )
            for row in rows
        ]

    def list_rules(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM routing_rules ORDER BY priority, name"
        ).fetchall()
        return [dict(row) for row in rows]

    def list_decisions(self, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT
                d.id, d.action, d.status, d.destination, d.reason,
                d.metadata_json, d.created_at,
                m.id AS message_id, m.sender_email, m.subject, m.category,
                m.confidence, m.classifier_source, m.thread_key
            FROM decisions AS d
            JOIN messages AS m ON m.id = d.message_id
            ORDER BY d.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_message(self, message_id: int) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM messages WHERE id = ?", (message_id,)
        ).fetchone()
        return dict(row) if row else None

    def is_unchanged(self, *, mailbox: str, external_uid: str, body_hash: str) -> bool:
        row = self.connection.execute(
            """
            SELECT body_hash FROM messages
            WHERE mailbox = ? AND external_uid = ?
            """,
            (mailbox, external_uid),
        ).fetchone()
        return bool(row and row["body_hash"] == body_hash)

    def has_uid(self, *, mailbox: str, external_uid: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM messages WHERE mailbox = ? AND external_uid = ?",
            (mailbox, external_uid),
        ).fetchone()
        return row is not None

    def thread_history(self, thread_key: str, *, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT id, sender_email, subject, body_preview, category, destination,
                   received_at, classifier_source
            FROM messages
            WHERE thread_key = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (thread_key, limit),
        ).fetchall()
        return [dict(row) for row in rows]
