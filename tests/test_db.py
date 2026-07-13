from __future__ import annotations

import stat
import tempfile
import unittest
from pathlib import Path

from mail_agent.db import Database
from mail_agent.models import Category, Classification, MailMessage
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


def classification(category: Category = Category.PERSONAL) -> Classification:
    return Classification(
        category=category,
        confidence=0.7,
        rationale="Test classification.",
        destination="Inbox" if category is Category.PERSONAL else "Support",
        source="test",
    )


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = Database(":memory:")

    def tearDown(self) -> None:
        self.database.close()

    def test_save_is_idempotent_per_mailbox_uid(self) -> None:
        first_id = self.database.save_message(mail(), classification())
        second_id = self.database.save_message(mail(), classification(Category.SUPPORT))

        count = self.database.connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        stored = self.database.get_message(first_id)

        self.assertEqual(first_id, second_id)
        self.assertEqual(count, 1)
        self.assertEqual(stored["category"], "support")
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

    def test_feedback_and_rule_are_persisted(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        feedback_id = self.database.add_feedback(
            message_id=message_id,
            correct_category=Category.SUPPORT,
            correct_destination="Support",
            note="Human support response",
        )
        rule_id = self.database.add_rule(
            RoutingRule(
                name="support-sender",
                field="sender_email",
                pattern=r"^sender@example\.com$",
                category=Category.SUPPORT,
                destination="Support",
                priority=10,
            )
        )

        rules = self.database.load_rules()

        self.assertGreater(feedback_id, 0)
        self.assertGreater(rule_id, 0)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].category, Category.SUPPORT)
        self.assertEqual(rules[0].priority, 10)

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

        self.database.update_decision(
            decision_id, status="sent", reason="Delivered."
        )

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


if __name__ == "__main__":
    unittest.main()
