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

CREATE TABLE IF NOT EXISTS category_routes (
    category TEXT PRIMARY KEY,
    destination TEXT NOT NULL,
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

    def upsert_rule(self, rule: RoutingRule) -> int:
        """Create or replace a deterministically named learned rule."""

        timestamp = _now()
        self.connection.execute(
            """
            INSERT INTO routing_rules (
                name, field, pattern, category, destination, priority,
                enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                field = excluded.field,
                pattern = excluded.pattern,
                category = excluded.category,
                destination = excluded.destination,
                priority = excluded.priority,
                enabled = excluded.enabled,
                updated_at = excluded.updated_at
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
        row = self.connection.execute(
            "SELECT id FROM routing_rules WHERE name = ?", (rule.name,)
        ).fetchone()
        self.connection.commit()
        if row is None:
            raise RuntimeError("failed to persist learned routing rule")
        return int(row["id"])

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

    def set_category_route(self, category: Category, destination: str) -> None:
        timestamp = _now()
        self.connection.execute(
            """
            INSERT INTO category_routes (
                category, destination, created_at, updated_at
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(category) DO UPDATE SET
                destination = excluded.destination,
                updated_at = excluded.updated_at
            """,
            (category.value, destination, timestamp, timestamp),
        )
        self.connection.commit()

    def load_category_routes(self) -> dict[Category, str]:
        rows = self.connection.execute(
            "SELECT category, destination FROM category_routes ORDER BY category"
        ).fetchall()
        return {Category(str(row["category"])): str(row["destination"]) for row in rows}

    def list_category_routes(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT category, destination, created_at, updated_at "
            "FROM category_routes ORDER BY category"
        ).fetchall()
        return [dict(row) for row in rows]

    def destination_choices(self) -> list[str]:
        rows = self.connection.execute(
            """
            SELECT destination FROM messages
            UNION SELECT correct_destination FROM feedback
            UNION SELECT destination FROM routing_rules
            UNION SELECT destination FROM category_routes
            ORDER BY destination COLLATE NOCASE
            """
        ).fetchall()
        return [str(row["destination"]) for row in rows if str(row["destination"]).strip()]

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

    def record_review(
        self,
        *,
        message_id: int,
        status: str,
        category: Category,
        destination: str,
        note: str = "",
    ) -> int:
        if status not in {"accepted", "corrected"}:
            raise ValueError("review status must be accepted or corrected")
        reason = (
            "Owner accepted the classification."
            if status == "accepted"
            else "Owner corrected the classification."
        )
        return self.record_decision(
            message_id=message_id,
            action="review",
            status=status,
            destination=destination,
            reason=reason,
            metadata={
                "category": category.value,
                "destination": destination,
                "note": note[:2_000],
            },
        )

    @staticmethod
    def _classification_metadata(raw: object) -> dict[str, Any]:
        if not isinstance(raw, str) or not raw:
            return {}
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}

    def list_messages_for_review(
        self,
        *,
        limit: int = 100,
        category: Category | None = None,
        review_state: str = "unreviewed",
        query: str = "",
    ) -> list[dict[str, Any]]:
        if review_state not in {"unreviewed", "reviewed", "all"}:
            raise ValueError("review state must be unreviewed, reviewed, or all")
        if not 1 <= limit <= 500:
            raise ValueError("review limit must be between 1 and 500")

        effective_category = """
            COALESCE(
                (SELECT f.correct_category FROM feedback AS f
                 WHERE f.message_id = m.id ORDER BY f.id DESC LIMIT 1),
                m.category
            )
        """
        review_status = """
            (SELECT d.status FROM decisions AS d
             WHERE d.message_id = m.id AND d.action = 'review'
             ORDER BY d.id DESC LIMIT 1)
        """
        conditions: list[str] = []
        parameters: list[Any] = []
        if category is not None:
            conditions.append(f"{effective_category} = ?")
            parameters.append(category.value)
        if review_state == "unreviewed":
            conditions.append(f"{review_status} IS NULL")
        elif review_state == "reviewed":
            conditions.append(f"{review_status} IS NOT NULL")
        normalized_query = query.strip()[:200]
        if normalized_query:
            conditions.append(
                "(m.sender_email LIKE ? OR m.sender_name LIKE ? "
                "OR m.subject LIKE ? OR m.body_preview LIKE ?)"
            )
            search = f"%{normalized_query}%"
            parameters.extend((search, search, search, search))
        where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""
        parameters.append(limit)

        rows = self.connection.execute(
            f"""
            SELECT
                m.id, m.mailbox, m.external_uid, m.internet_message_id,
                m.thread_key, m.sender_email, m.sender_name, m.subject,
                m.received_at, m.body_preview, m.category AS original_category,
                m.confidence, m.rationale,
                m.destination AS original_destination, m.classifier_source,
                m.ingested_at, m.updated_at,
                {effective_category} AS category,
                COALESCE(
                    (SELECT f.correct_destination FROM feedback AS f
                     WHERE f.message_id = m.id ORDER BY f.id DESC LIMIT 1),
                    m.destination
                ) AS destination,
                {review_status} AS review_status,
                (SELECT d.metadata_json FROM decisions AS d
                 WHERE d.message_id = m.id AND d.action = 'classify'
                 ORDER BY d.id DESC LIMIT 1) AS classification_metadata
            FROM messages AS m
            {where_clause}
            ORDER BY m.id DESC
            LIMIT ?
            """,
            parameters,
        ).fetchall()

        messages: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            metadata = self._classification_metadata(item.pop("classification_metadata"))
            item["important"] = bool(metadata.get("important", False))
            item["importance_confidence"] = float(
                metadata.get("importance_confidence", item["confidence"])
            )
            signals = metadata.get("signals", [])
            item["signals"] = signals if isinstance(signals, list) else []
            item["corrected"] = item["category"] != item["original_category"]
            messages.append(item)
        return messages

    def dashboard_summary(self) -> dict[str, Any]:
        totals = self.connection.execute(
            """
            SELECT
                COUNT(*) AS messages,
                SUM(CASE WHEN NOT EXISTS (
                    SELECT 1 FROM decisions AS d
                    WHERE d.message_id = m.id AND d.action = 'review'
                ) THEN 1 ELSE 0 END) AS unreviewed
            FROM messages AS m
            """
        ).fetchone()
        corrected = self.connection.execute(
            "SELECT COUNT(DISTINCT message_id) FROM feedback"
        ).fetchone()[0]
        active_rules = self.connection.execute(
            "SELECT COUNT(*) FROM routing_rules WHERE enabled = 1"
        ).fetchone()[0]
        category_routes = self.connection.execute(
            "SELECT COUNT(*) FROM category_routes"
        ).fetchone()[0]
        category_rows = self.connection.execute(
            """
            SELECT
                COALESCE(
                    (SELECT f.correct_category FROM feedback AS f
                     WHERE f.message_id = m.id ORDER BY f.id DESC LIMIT 1),
                    m.category
                ) AS category,
                COUNT(*) AS count
            FROM messages AS m
            GROUP BY 1
            ORDER BY count DESC, category
            """
        ).fetchall()
        return {
            "messages": int(totals["messages"] or 0),
            "unreviewed": int(totals["unreviewed"] or 0),
            "corrected": int(corrected or 0),
            "active_rules": int(active_rules or 0),
            "category_routes": int(category_routes or 0),
            "categories": {str(row["category"]): int(row["count"]) for row in category_rows},
        }

    def message_context(self, message_id: int) -> dict[str, Any] | None:
        message = self.get_message(message_id)
        if message is None:
            return None
        decisions = self.connection.execute(
            """
            SELECT id, action, status, destination, reason, metadata_json, created_at
            FROM decisions WHERE message_id = ? ORDER BY id DESC
            """,
            (message_id,),
        ).fetchall()
        feedback = self.connection.execute(
            """
            SELECT id, correct_category, correct_destination, note, created_at
            FROM feedback WHERE message_id = ? ORDER BY id DESC
            """,
            (message_id,),
        ).fetchall()
        latest_feedback = feedback[0] if feedback else None
        message["original_category"] = message["category"]
        message["original_destination"] = message["destination"]
        if latest_feedback:
            message["category"] = latest_feedback["correct_category"]
            message["destination"] = latest_feedback["correct_destination"]
            message["corrected"] = True
        else:
            message["corrected"] = False
        classification = next(
            (row for row in decisions if row["action"] == "classify"),
            None,
        )
        review = next(
            (row for row in decisions if row["action"] == "review"),
            None,
        )
        metadata = self._classification_metadata(
            classification["metadata_json"] if classification else ""
        )
        message["important"] = bool(metadata.get("important", False))
        message["importance_confidence"] = float(
            metadata.get("importance_confidence", message["confidence"])
        )
        message["signals"] = metadata.get("signals", [])
        message["review_status"] = review["status"] if review else None
        message["decisions"] = [dict(row) for row in decisions]
        message["feedback"] = [dict(row) for row in feedback]
        message["thread"] = self.thread_history(str(message["thread_key"]), limit=20)
        return message

    def set_rule_enabled(self, rule_id: int, *, enabled: bool) -> None:
        cursor = self.connection.execute(
            "UPDATE routing_rules SET enabled = ?, updated_at = ? WHERE id = ?",
            (int(enabled), _now(), rule_id),
        )
        if cursor.rowcount != 1:
            self.connection.rollback()
            raise ValueError(f"routing rule {rule_id} does not exist")
        self.connection.commit()
