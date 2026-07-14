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

    def test_upsert_rule_replaces_previous_lesson_with_same_name(self) -> None:
        first = RoutingRule(
            name="learned-domain-fingerprint",
            field="sender_domain",
            pattern=r"^example\.com$",
            category=Category.MARKETING,
            destination="Marketing",
        )
        second = RoutingRule(
            name="learned-domain-fingerprint",
            field="sender_domain",
            pattern=r"^example\.com$",
            category=Category.SUPPORT,
            destination="Support",
        )

        first_id = self.database.upsert_rule(first)
        second_id = self.database.upsert_rule(second)
        rules = self.database.list_rules()

        self.assertEqual(first_id, second_id)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["category"], "support")
        self.assertEqual(rules[0]["destination"], "Support")

    def test_category_routes_are_upserted_and_appear_as_destination_choices(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        self.database.add_feedback(
            message_id=message_id,
            correct_category=Category.PERSONAL,
            correct_destination="Socials",
        )

        self.database.set_category_route(Category.MARKETING, "Marketing")
        self.database.set_category_route(Category.MARKETING, "Socials")

        routes = self.database.load_category_routes()
        destinations = self.database.destination_choices()
        summary = self.database.dashboard_summary()

        self.assertEqual(routes, {Category.MARKETING: "Socials"})
        self.assertIn("Inbox", destinations)
        self.assertIn("Socials", destinations)
        self.assertEqual(summary["category_routes"], 1)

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

    def test_review_queue_preserves_original_and_applies_latest_correction(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        self.database.record_decision(
            message_id=message_id,
            action="classify",
            status="completed",
            destination="Inbox",
            reason="Initial classification.",
            metadata={"important": False, "importance_confidence": 0.7},
        )

        before = self.database.list_messages_for_review()
        self.database.add_feedback(
            message_id=message_id,
            correct_category=Category.SUPPORT,
            correct_destination="Support",
            note="A support conversation.",
        )
        self.database.record_review(
            message_id=message_id,
            status="corrected",
            category=Category.SUPPORT,
            destination="Support",
        )
        after = self.database.list_messages_for_review(review_state="reviewed")

        self.assertEqual(before[0]["category"], "personal")
        self.assertEqual(after[0]["original_category"], "personal")
        self.assertEqual(after[0]["category"], "support")
        self.assertTrue(after[0]["corrected"])
        self.assertEqual(after[0]["review_status"], "corrected")

    def test_dashboard_summary_and_rule_toggle_track_review_state(self) -> None:
        message_id = self.database.save_message(mail(), classification())
        rule_id = self.database.add_rule(
            RoutingRule(
                name="toggle-me",
                field="sender_domain",
                pattern=r"^example\.com$",
                category=Category.PERSONAL,
                destination="Inbox",
            )
        )

        initial = self.database.dashboard_summary()
        self.database.record_review(
            message_id=message_id,
            status="accepted",
            category=Category.PERSONAL,
            destination="Inbox",
        )
        self.database.set_rule_enabled(rule_id, enabled=False)
        final = self.database.dashboard_summary()

        self.assertEqual(initial["messages"], 1)
        self.assertEqual(initial["unreviewed"], 1)
        self.assertEqual(initial["active_rules"], 1)
        self.assertEqual(final["unreviewed"], 0)
        self.assertEqual(final["active_rules"], 0)


if __name__ == "__main__":
    unittest.main()
