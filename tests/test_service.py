from __future__ import annotations

import unittest

from mail_agent.db import Database
from mail_agent.models import (
    AttentionPolicy,
    Classification,
    CleanupAction,
    MailMessage,
)
from mail_agent.policy import DecisionPolicy, PolicyConfig
from mail_agent.service import MailTriageService


def mail() -> MailMessage:
    return MailMessage(
        uid="42",
        mailbox="INBOX",
        message_id="<42@example>",
        thread_key="thread",
        sender_email="sender@example.com",
        sender_name="Sender",
        recipients=("owner@example.net",),
        subject="Action required",
        received_at="",
        body_text="Please review this.",
        body_hash="hash",
        headers={},
    )


class StaticClassifier:
    def __init__(self, result: Classification) -> None:
        self.result = result

    def classify(self, message: MailMessage) -> Classification:
        return self.result


class RecordingMover:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    def move_message(self, uid: str, destination: str) -> None:
        self.calls.append((uid, destination))
        if self.fail:
            raise OSError("move failed")


class RecordingNotifier:
    name = "recording"

    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    def notify(self, *, title: str, body: str) -> None:
        self.calls.append((title, body))
        if self.fail:
            raise OSError("notify failed")


def result(
    *,
    notify: bool = False,
    cleanup: CleanupAction = CleanupAction.KEEP,
) -> Classification:
    return Classification(
        destination="Inbox" if notify else "Promotions",
        attention=AttentionPolicy.RADAR if notify else AttentionPolicy.QUIET,
        cleanup=cleanup,
        confidence=0.9,
        rationale="Observable test signals.",
        notification_summary="A concise fact from this message.",
        source="test",
    )


class MailTriageServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = Database(":memory:")

    def tearDown(self) -> None:
        self.database.close()

    def test_shadow_mode_records_classification_and_simulation(self) -> None:
        service = MailTriageService(
            database=self.database,
            classifier=StaticClassifier(result()),
            policy=DecisionPolicy(PolicyConfig(dry_run=True)),
        )

        processed = service.process(mail())
        decisions = list(reversed(self.database.list_decisions()))

        self.assertEqual(processed.route_status, "simulated")
        self.assertEqual([item["action"] for item in decisions], ["classify", "would-move"])
        self.assertEqual(decisions[1]["status"], "simulated")

    def test_allowlisted_execution_calls_mover(self) -> None:
        class AuditingMover(RecordingMover):
            def move_message(inner_self, uid: str, destination: str) -> None:
                latest = self.database.list_decisions()[0]
                self.assertEqual(latest["action"], "move")
                self.assertEqual(latest["status"], "pending")
                super().move_message(uid, destination)

        mover = AuditingMover()
        service = MailTriageService(
            database=self.database,
            classifier=StaticClassifier(result()),
            policy=DecisionPolicy(
                PolicyConfig(
                    dry_run=False,
                    allowed_destinations=frozenset({"Promotions"}),
                )
            ),
        )

        processed = service.process(mail(), mover=mover)

        self.assertEqual(processed.route_status, "executed")
        self.assertEqual(mover.calls, [("42", "Promotions")])

    def test_execution_without_mover_is_audited_as_blocked(self) -> None:
        service = MailTriageService(
            database=self.database,
            classifier=StaticClassifier(result()),
            policy=DecisionPolicy(
                PolicyConfig(
                    dry_run=False,
                    allowed_destinations=frozenset({"Promotions"}),
                )
            ),
        )

        processed = service.process(mail())

        self.assertEqual(processed.route_status, "blocked")
        self.assertEqual(self.database.list_decisions()[0]["status"], "blocked")

    def test_radar_notification_is_sent_with_the_consumable_summary(self) -> None:
        notifier = RecordingNotifier()
        service = MailTriageService(
            database=self.database,
            classifier=StaticClassifier(result(notify=True)),
            policy=DecisionPolicy(PolicyConfig(attention_threshold=0.8)),
            notifier=notifier,
        )

        processed = service.process(mail())

        self.assertEqual(processed.notification_status, "sent")
        self.assertEqual(len(notifier.calls), 1)
        self.assertNotIn("Please review this", notifier.calls[0][1])
        self.assertNotIn("Observable test signals", notifier.calls[0][1])
        self.assertIn("A concise fact from this message.", notifier.calls[0][1])
        self.assertIn("Filed in Inbox", notifier.calls[0][1])
        self.assertEqual(self.database.list_decisions()[0]["action"], "notify")

    def test_notification_failure_does_not_abort_processing(self) -> None:
        service = MailTriageService(
            database=self.database,
            classifier=StaticClassifier(result(notify=True)),
            policy=DecisionPolicy(PolicyConfig(attention_threshold=0.8)),
            notifier=RecordingNotifier(fail=True),
        )

        processed = service.process(mail())

        self.assertEqual(processed.notification_status, "failed")
        self.assertEqual(self.database.list_decisions()[0]["status"], "failed")

    def test_cleanup_is_only_proposed_and_audited(self) -> None:
        service = MailTriageService(
            database=self.database,
            classifier=StaticClassifier(result(cleanup=CleanupAction.UNSUBSCRIBE)),
            policy=DecisionPolicy(PolicyConfig(dry_run=True)),
        )

        service.process(mail())
        decisions = self.database.list_decisions()

        proposal = next(item for item in decisions if item["action"] == "unsubscribe")
        self.assertEqual(proposal["status"], "proposed")
        self.assertIn("did not call", proposal["reason"])


if __name__ == "__main__":
    unittest.main()
