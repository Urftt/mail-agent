from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mail_agent.models import (
    LEGACY_DESTINATION_MAP,
    AttentionPolicy,
    Classification,
    CleanupAction,
    MailMessage,
    default_attention_for,
)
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
    category TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL,
    rationale TEXT NOT NULL,
    destination TEXT NOT NULL,
    attention_policy TEXT NOT NULL DEFAULT 'quiet',
    cleanup_action TEXT NOT NULL DEFAULT 'keep',
    notification_summary TEXT NOT NULL DEFAULT '',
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
    correct_category TEXT NOT NULL DEFAULT '',
    correct_destination TEXT NOT NULL,
    correct_attention TEXT NOT NULL DEFAULT 'quiet',
    correct_cleanup TEXT NOT NULL DEFAULT 'keep',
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
    attention_policy TEXT,
    cleanup_action TEXT,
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


CURRENT_SCHEMA_VERSION = 2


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
        self._migrate_attention_model()
        self.connection.commit()

    def _table_columns(self, table: str) -> set[str]:
        rows = self.connection.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(row["name"]) for row in rows}

    def _migrate_attention_model(self) -> None:
        version = int(self.connection.execute("PRAGMA user_version").fetchone()[0])
        if version >= CURRENT_SCHEMA_VERSION:
            return

        additions = {
            "messages": {
                "attention_policy": "TEXT NOT NULL DEFAULT 'quiet'",
                "cleanup_action": "TEXT NOT NULL DEFAULT 'keep'",
                "notification_summary": "TEXT NOT NULL DEFAULT ''",
            },
            "feedback": {
                "correct_attention": "TEXT NOT NULL DEFAULT 'quiet'",
                "correct_cleanup": "TEXT NOT NULL DEFAULT 'keep'",
            },
            "routing_rules": {
                "attention_policy": "TEXT",
                "cleanup_action": "TEXT",
            },
        }
        for table, columns in additions.items():
            existing = self._table_columns(table)
            for name, declaration in columns.items():
                if name not in existing:
                    self.connection.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {declaration}"
                    )

        classification_rows = self.connection.execute(
            """
            SELECT m.id, m.subject, m.sender_email, m.category, m.destination,
                   (SELECT d.metadata_json FROM decisions AS d
                    WHERE d.message_id = m.id AND d.action = 'classify'
                    ORDER BY d.id DESC LIMIT 1) AS metadata_json
            FROM messages AS m
            """
        ).fetchall()
        for row in classification_rows:
            destination = LEGACY_DESTINATION_MAP.get(
                str(row["destination"]), str(row["destination"])
            )
            attention = default_attention_for(destination)
            cleanup = CleanupAction.KEEP
            legacy_category = str(row["category"] or "").casefold()
            metadata = self._classification_metadata(row["metadata_json"])
            if legacy_category in {"important", "suspicious"} or bool(
                metadata.get("important", False)
            ):
                attention = AttentionPolicy.RADAR
            if legacy_category == "spam":
                cleanup = CleanupAction.DELETE
            summary = ""
            if attention.notifies_now:
                subject = " ".join(str(row["subject"] or "New message").split())[:180]
                summary = f"{subject} — from {row['sender_email']}"[:280]
            self.connection.execute(
                """
                UPDATE messages
                SET destination = ?, attention_policy = ?, cleanup_action = ?,
                    notification_summary = ?
                WHERE id = ?
                """,
                (destination, attention.value, cleanup.value, summary, int(row["id"])),
            )
        feedback_rows = self.connection.execute(
            "SELECT id, message_id, correct_category, correct_destination FROM feedback"
        ).fetchall()
        for row in feedback_rows:
            destination = LEGACY_DESTINATION_MAP.get(
                str(row["correct_destination"]), str(row["correct_destination"])
            )
            attention = default_attention_for(destination)
            cleanup = CleanupAction.KEEP
            legacy_category = str(row["correct_category"] or "").casefold()
            if legacy_category in {"important", "suspicious"}:
                attention = AttentionPolicy.RADAR
            if legacy_category == "spam":
                cleanup = CleanupAction.DELETE
            self.connection.execute(
                """
                UPDATE feedback
                SET correct_destination = ?, correct_attention = ?, correct_cleanup = ?
                WHERE id = ?
                """,
                (destination, attention.value, cleanup.value, int(row["id"])),
            )

        rule_rows = self.connection.execute(
            "SELECT id, category, destination FROM routing_rules"
        ).fetchall()
        for row in rule_rows:
            destination = LEGACY_DESTINATION_MAP.get(
                str(row["destination"]), str(row["destination"])
            )
            attention = default_attention_for(destination)
            cleanup = CleanupAction.KEEP
            legacy_category = str(row["category"] or "").casefold()
            if legacy_category in {"important", "suspicious"}:
                attention = AttentionPolicy.RADAR
            if legacy_category == "spam":
                cleanup = CleanupAction.DELETE
            self.connection.execute(
                """
                UPDATE routing_rules
                SET destination = ?, attention_policy = ?, cleanup_action = ?
                WHERE id = ?
                """,
                (destination, attention.value, cleanup.value, int(row["id"])),
            )

        self.connection.execute(f"PRAGMA user_version = {CURRENT_SCHEMA_VERSION}")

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
            "",
            classification.confidence,
            classification.rationale,
            classification.destination,
            classification.attention.value,
            classification.cleanup.value,
            classification.notification_summary,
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
                rationale, destination, attention_policy, cleanup_action,
                notification_summary, classifier_source, ingested_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                attention_policy = excluded.attention_policy,
                cleanup_action = excluded.cleanup_action,
                notification_summary = excluded.notification_summary,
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
        correct_destination: str,
        correct_attention: AttentionPolicy,
        correct_cleanup: CleanupAction,
        note: str = "",
    ) -> int:
        cursor = self.connection.execute(
            """
            INSERT INTO feedback (
                message_id, correct_category, correct_destination,
                correct_attention, correct_cleanup, note, created_at
            ) VALUES (?, '', ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                correct_destination,
                correct_attention.value,
                correct_cleanup.value,
                note,
                _now(),
            ),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def add_rule(self, rule: RoutingRule) -> int:
        timestamp = _now()
        cursor = self.connection.execute(
            """
            INSERT INTO routing_rules (
                name, field, pattern, category, destination, attention_policy,
                cleanup_action, priority, enabled, created_at, updated_at
            ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rule.name,
                rule.field,
                rule.pattern,
                rule.destination,
                rule.attention.value if rule.attention else None,
                rule.cleanup.value if rule.cleanup else None,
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
                name, field, pattern, category, destination, attention_policy,
                cleanup_action, priority, enabled, created_at, updated_at
            ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                field = excluded.field,
                pattern = excluded.pattern,
                destination = excluded.destination,
                attention_policy = excluded.attention_policy,
                cleanup_action = excluded.cleanup_action,
                priority = excluded.priority,
                enabled = excluded.enabled,
                updated_at = excluded.updated_at
            """,
            (
                rule.name,
                rule.field,
                rule.pattern,
                rule.destination,
                rule.attention.value if rule.attention else None,
                rule.cleanup.value if rule.cleanup else None,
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
                destination=str(row["destination"]),
                attention=(
                    AttentionPolicy(str(row["attention_policy"]))
                    if row["attention_policy"]
                    else None
                ),
                cleanup=(
                    CleanupAction(str(row["cleanup_action"]))
                    if row["cleanup_action"]
                    else None
                ),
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

    def destination_choices(self) -> list[str]:
        rows = self.connection.execute(
            """
            SELECT destination FROM messages
            UNION SELECT correct_destination FROM feedback
            UNION SELECT destination FROM routing_rules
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
                m.id AS message_id, m.sender_email, m.subject,
                m.attention_policy, m.cleanup_action, m.confidence,
                m.classifier_source, m.thread_key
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
            SELECT id, sender_email, subject, body_preview, destination,
                   attention_policy, cleanup_action, received_at, classifier_source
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
        destination: str,
        attention: AttentionPolicy,
        cleanup: CleanupAction,
        note: str = "",
    ) -> int:
        if status not in {"accepted", "corrected"}:
            raise ValueError("review status must be accepted or corrected")
        reason = (
            "Owner accepted the handling outcome."
            if status == "accepted"
            else "Owner corrected the handling outcome."
        )
        return self.record_decision(
            message_id=message_id,
            action="review",
            status=status,
            destination=destination,
            reason=reason,
            metadata={
                "destination": destination,
                "attention": attention.value,
                "cleanup": cleanup.value,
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
        destination: str | None = None,
        review_state: str = "unreviewed",
        query: str = "",
    ) -> list[dict[str, Any]]:
        if review_state not in {"unreviewed", "reviewed", "all"}:
            raise ValueError("review state must be unreviewed, reviewed, or all")
        if not 1 <= limit <= 500:
            raise ValueError("review limit must be between 1 and 500")

        effective_destination = """
            COALESCE(
                (SELECT f.correct_destination FROM feedback AS f
                 WHERE f.message_id = m.id ORDER BY f.id DESC LIMIT 1),
                m.destination
            )
        """
        effective_attention = """
            COALESCE(
                (SELECT f.correct_attention FROM feedback AS f
                 WHERE f.message_id = m.id ORDER BY f.id DESC LIMIT 1),
                m.attention_policy
            )
        """
        effective_cleanup = """
            COALESCE(
                (SELECT f.correct_cleanup FROM feedback AS f
                 WHERE f.message_id = m.id ORDER BY f.id DESC LIMIT 1),
                m.cleanup_action
            )
        """
        review_status = """
            (SELECT d.status FROM decisions AS d
             WHERE d.message_id = m.id AND d.action = 'review'
             ORDER BY d.id DESC LIMIT 1)
        """
        conditions: list[str] = []
        parameters: list[Any] = []
        if destination:
            conditions.append(f"{effective_destination} = ?")
            parameters.append(destination)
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
                m.received_at, m.body_preview, m.confidence, m.rationale,
                m.destination AS original_destination,
                m.attention_policy AS original_attention,
                m.cleanup_action AS original_cleanup,
                m.notification_summary, m.classifier_source,
                m.ingested_at, m.updated_at,
                {effective_destination} AS destination,
                {effective_attention} AS attention,
                {effective_cleanup} AS cleanup,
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
            item["attention_confidence"] = float(
                metadata.get(
                    "attention_confidence",
                    metadata.get("importance_confidence", item["confidence"]),
                )
            )
            signals = metadata.get("signals", [])
            item["signals"] = signals if isinstance(signals, list) else []
            item["corrected"] = any(
                item[field] != item[f"original_{field}"]
                for field in ("destination", "attention", "cleanup")
            )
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
        destination_rows = self.connection.execute(
            """
            SELECT
                COALESCE(
                    (SELECT f.correct_destination FROM feedback AS f
                     WHERE f.message_id = m.id ORDER BY f.id DESC LIMIT 1),
                    m.destination
                ) AS destination,
                COUNT(*) AS count
            FROM messages AS m
            GROUP BY 1
            ORDER BY count DESC, destination
            """
        ).fetchall()
        return {
            "messages": int(totals["messages"] or 0),
            "unreviewed": int(totals["unreviewed"] or 0),
            "corrected": int(corrected or 0),
            "active_rules": int(active_rules or 0),
            "destinations": {
                str(row["destination"]): int(row["count"])
                for row in destination_rows
            },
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
            SELECT id, correct_destination, correct_attention, correct_cleanup,
                   note, created_at
            FROM feedback WHERE message_id = ? ORDER BY id DESC
            """,
            (message_id,),
        ).fetchall()
        latest_feedback = feedback[0] if feedback else None
        message["original_destination"] = message["destination"]
        message["original_attention"] = message["attention_policy"]
        message["original_cleanup"] = message["cleanup_action"]
        if latest_feedback:
            message["destination"] = latest_feedback["correct_destination"]
            message["attention_policy"] = latest_feedback["correct_attention"]
            message["cleanup_action"] = latest_feedback["correct_cleanup"]
        message["attention"] = message["attention_policy"]
        message["cleanup"] = message["cleanup_action"]
        message["corrected"] = any(
            message[field] != message[f"original_{field}"]
            for field in ("destination", "attention", "cleanup")
        )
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
        message["attention_confidence"] = float(
            metadata.get(
                "attention_confidence",
                metadata.get("importance_confidence", message["confidence"]),
            )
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
