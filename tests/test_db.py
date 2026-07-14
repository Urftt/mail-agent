from __future__ import annotations

import json
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path

from mail_agent.db import CURRENT_SCHEMA_VERSION, Database
from mail_agent.models import (
    AttentionPolicy,
    Classification,
    CleanupAction,
    MailMessage,
)
from mail_agent.rules import RoutingRule


def mail(uid: str = "1", *, thread_key: str = "thread") -> MailMessage:
    return MailMessage(
        uid=uid,
        mailbox="INBOX",
        message_id=f"<{uid}@example>",
        thread_key=thread_key,
        sender_email="sender@example.com",
        sender_name="Sender",
        recipients=("owner@example.net",),
        subject=f"Subject {uid}",
        received_at="",
        body_text="Body content",
        body_hash=f"hash-{uid}",
        headers={"from": "sender@example.com"},
    )


def classification(
    *,
    destination: str = "Inbox",
    attention: AttentionPolicy = AttentionPolicy.RADAR,
    cleanup: CleanupAction = CleanupAction.KEEP,
) -> Classification:
    return Classification(
        destination=destination,
        attention=attention,
        cleanup=cleanup,
        confidence=0.7,
        rationale="Test classification.",
        notification_summary="A concise summary.",
        source="test",
    )


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = Database(":memory:")

    def tearDown(self) -> None:
        self.database.close()

    def test_save_is_idempotent_per_mailbox_uid(self) -> None:
        first_id = self.database.save_message(mail(), classification())
        second_id = self.database.save_message(
            mail(),
            classification(
                destination="Records",
                attention=AttentionPolicy.ONCE,
            ),
        )

        count = self.database.connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        stored = self.database.get_message(first_id)

        self.assertEqual(first_id, second_id)
        self.assertEqual(count, 1)
        self.assertEqual(stored["destination"], "Records")
        self.assertEqual(stored["attention_policy"], "once")
        self.assertTrue(
            self.database.is_unchanged(
                mailbox="INBOX", external_uid="1", body_hash="hash-1"
            )
        )

    def test_audit_decision_joins_message_context(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        self.database.record_decision(
            message_id=message_id,
            action="classify",
            status="completed",
            destination="Inbox",
            reason="Kept safely.",
            metadata={"confidence": 0.7},
        )

        decisions = self.database.list_decisions()

        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["subject"], "Subject 1")
        self.assertEqual(decisions[0]["reason"], "Kept safely.")

    def test_feedback_and_rule_preserve_complete_outcome(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        feedback_id = self.database.add_feedback(
            message_id=message_id,
            correct_destination="Records",
            correct_attention=AttentionPolicy.ONCE,
            correct_cleanup=CleanupAction.KEEP,
            note="Tell me once and file it.",
        )
        rule_id = self.database.add_rule(
            RoutingRule(
                name="receipt-sender",
                field="sender_email",
                pattern=r"^sender@example\.com$",
                destination="Records",
                attention=AttentionPolicy.ONCE,
                cleanup=CleanupAction.KEEP,
                priority=10,
            )
        )

        rules = self.database.load_rules()

        self.assertGreater(feedback_id, 0)
        self.assertGreater(rule_id, 0)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].destination, "Records")
        self.assertIs(rules[0].attention, AttentionPolicy.ONCE)
        self.assertEqual(rules[0].priority, 10)

    def test_upsert_rule_replaces_previous_outcome_with_same_name(self) -> None:
        first = RoutingRule(
            name="learned-domain-fingerprint",
            field="sender_domain",
            pattern=r"^example\.com$",
            destination="Promotions",
            attention=AttentionPolicy.QUIET,
        )
        second = RoutingRule(
            name="learned-domain-fingerprint",
            field="sender_domain",
            pattern=r"^example\.com$",
            destination="Records",
            attention=AttentionPolicy.ONCE,
        )

        first_id = self.database.upsert_rule(first)
        second_id = self.database.upsert_rule(second)
        rules = self.database.list_rules()

        self.assertEqual(first_id, second_id)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["destination"], "Records")
        self.assertEqual(rules[0]["attention_policy"], "once")

    def test_destination_choices_include_feedback_and_rules(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        self.database.add_feedback(
            message_id=message_id,
            correct_destination="Social",
            correct_attention=AttentionPolicy.QUIET,
            correct_cleanup=CleanupAction.KEEP,
        )
        self.database.add_rule(
            RoutingRule(
                name="offers",
                field="subject",
                pattern="sale",
                destination="Promotions",
                attention=AttentionPolicy.QUIET,
            )
        )

        destinations = self.database.destination_choices()
        summary = self.database.dashboard_summary()

        self.assertIn("Inbox", destinations)
        self.assertIn("Social", destinations)
        self.assertIn("Promotions", destinations)
        self.assertEqual(summary["active_rules"], 1)

    def test_thread_history_groups_related_messages(self) -> None:
        self.database.save_message(mail("1", thread_key="same"), classification())
        self.database.save_message(mail("2", thread_key="same"), classification())
        self.database.save_message(mail("3", thread_key="other"), classification())

        history = self.database.thread_history("same")

        self.assertEqual([item["subject"] for item in history], ["Subject 2", "Subject 1"])

    def test_pending_decision_can_be_completed(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        decision_id = self.database.record_decision(
            message_id=message_id,
            action="notify",
            status="pending",
            reason="Pending.",
        )

        self.database.update_decision(decision_id, status="sent", reason="Delivered.")

        decision = self.database.list_decisions()[0]
        self.assertEqual(decision["status"], "sent")
        self.assertEqual(decision["reason"], "Delivered.")

    def test_database_file_is_owner_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private" / "mail.sqlite3"
            database = Database(path)
            database.close()

            mode = stat.S_IMODE(path.stat().st_mode)
            parent_mode = stat.S_IMODE(path.parent.stat().st_mode)

        self.assertEqual(mode, 0o600)
        self.assertEqual(parent_mode, 0o700)

    def test_review_queue_preserves_original_and_applies_latest_correction(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        self.database.record_decision(
            message_id=message_id,
            action="classify",
            status="completed",
            destination="Inbox",
            reason="Initial classification.",
            metadata={"attention": "radar", "attention_confidence": 0.7},
        )

        before = self.database.list_messages_for_review()
        self.database.add_feedback(
            message_id=message_id,
            correct_destination="Records",
            correct_attention=AttentionPolicy.ONCE,
            correct_cleanup=CleanupAction.KEEP,
            note="FYI only.",
        )
        self.database.record_review(
            message_id=message_id,
            status="corrected",
            destination="Records",
            attention=AttentionPolicy.ONCE,
            cleanup=CleanupAction.KEEP,
        )
        after = self.database.list_messages_for_review(review_state="reviewed")

        self.assertEqual(before[0]["destination"], "Inbox")
        self.assertEqual(after[0]["original_destination"], "Inbox")
        self.assertEqual(after[0]["destination"], "Records")
        self.assertEqual(after[0]["attention"], "once")
        self.assertTrue(after[0]["corrected"])
        self.assertEqual(after[0]["review_status"], "corrected")

    def test_dashboard_summary_and_rule_toggle_track_review_state(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        rule_id = self.database.add_rule(
            RoutingRule(
                name="toggle-me",
                field="sender_domain",
                pattern=r"^example\.com$",
                destination="Inbox",
                attention=AttentionPolicy.RADAR,
            )
        )

        initial = self.database.dashboard_summary()
        self.database.record_review(
            message_id=message_id,
            status="accepted",
            destination="Inbox",
            attention=AttentionPolicy.RADAR,
            cleanup=CleanupAction.KEEP,
        )
        self.database.set_rule_enabled(rule_id, enabled=False)
        final = self.database.dashboard_summary()

        self.assertEqual(initial["messages"], 1)
        self.assertEqual(initial["unreviewed"], 1)
        self.assertEqual(initial["active_rules"], 1)
        self.assertEqual(final["unreviewed"], 0)
        self.assertEqual(final["active_rules"], 0)


class LegacyMigrationTests(unittest.TestCase):
    def test_old_categories_are_migrated_without_rewriting_the_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            connection = sqlite3.connect(path)
            connection.executescript(
                """
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, mailbox TEXT NOT NULL,
                    external_uid TEXT NOT NULL, internet_message_id TEXT NOT NULL DEFAULT '',
                    thread_key TEXT NOT NULL, sender_email TEXT NOT NULL,
                    sender_name TEXT NOT NULL DEFAULT '', recipients_json TEXT NOT NULL DEFAULT '[]',
                    subject TEXT NOT NULL DEFAULT '', received_at TEXT NOT NULL DEFAULT '',
                    body_preview TEXT NOT NULL DEFAULT '', body_hash TEXT NOT NULL,
                    headers_json TEXT NOT NULL DEFAULT '{}', category TEXT NOT NULL,
                    confidence REAL NOT NULL, rationale TEXT NOT NULL, destination TEXT NOT NULL,
                    classifier_source TEXT NOT NULL, ingested_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, UNIQUE(mailbox, external_uid)
                );
                CREATE TABLE decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL,
                    action TEXT NOT NULL, status TEXT NOT NULL, destination TEXT,
                    reason TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL,
                    correct_category TEXT NOT NULL, correct_destination TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
                );
                CREATE TABLE routing_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
                    field TEXT NOT NULL, pattern TEXT NOT NULL, category TEXT,
                    destination TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 100,
                    enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            connection.execute(
                """
                INSERT INTO messages (
                    mailbox, external_uid, thread_key, sender_email, subject,
                    body_hash, category, confidence, rationale, destination,
                    classifier_source, ingested_at, updated_at
                ) VALUES ('INBOX', '1', 'thread', 'shop@example.com', 'Receipt',
                          'hash', 'transactional', 0.8, 'Legacy.', 'Transactions',
                          'test', 'now', 'now')
                """
            )
            message_id = int(connection.execute("SELECT id FROM messages").fetchone()[0])
            connection.execute(
                """
                INSERT INTO decisions (
                    message_id, action, status, destination, reason, metadata_json, created_at
                ) VALUES (?, 'classify', 'completed', 'Transactions', 'Legacy.', ?, 'now')
                """,
                (message_id, json.dumps({"important": False})),
            )
            connection.execute(
                """
                INSERT INTO feedback (
                    message_id, correct_category, correct_destination, note, created_at
                ) VALUES (?, 'newsletter', 'Newsletters', 'Read later.', 'now')
                """,
                (message_id,),
            )
            connection.execute(
                """
                INSERT INTO routing_rules (
                    name, field, pattern, category, destination, created_at, updated_at
                ) VALUES ('legacy-promo', 'subject', 'sale', 'marketing', 'Marketing', 'now', 'now')
                """
            )
            connection.commit()
            connection.close()

            with Database(path) as database:
                context = database.message_context(message_id)
                rules = database.list_rules()
                ledger_destination = database.list_decisions()[0]["destination"]
                version = database.connection.execute("PRAGMA user_version").fetchone()[0]

        self.assertEqual(version, CURRENT_SCHEMA_VERSION)
        self.assertEqual(context["original_destination"], "Records")
        self.assertEqual(context["destination"], "Read Later")
        self.assertEqual(context["attention"], "digest")
        self.assertEqual(rules[0]["destination"], "Promotions")
        self.assertEqual(rules[0]["attention_policy"], "quiet")
        self.assertEqual(ledger_destination, "Transactions")


if __name__ == "__main__":
    unittest.main()
