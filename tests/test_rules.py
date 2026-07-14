from __future__ import annotations

import unittest

from mail_agent.models import (
    AttentionPolicy,
    Classification,
    CleanupAction,
    MailMessage,
)
from mail_agent.rules import RoutingRule, RuleEngine


def mail() -> MailMessage:
    return MailMessage(
        uid="1",
        mailbox="INBOX",
        message_id="<1@example>",
        thread_key="thread",
        sender_email="news@shop.example",
        sender_name="Shop",
        recipients=("owner@example.net",),
        subject="Sale",
        received_at="",
        body_text="Body",
        body_hash="hash",
        headers={},
    )


class RoutingRuleTests(unittest.TestCase):
    def test_invalid_regex_is_rejected_at_creation(self) -> None:
        with self.assertRaisesRegex(ValueError, "invalid regex"):
            RoutingRule(
                name="bad",
                field="subject",
                pattern="(",
                destination="Inbox",
            )

    def test_destination_control_characters_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "controls"):
            RoutingRule(
                name="bad-destination",
                field="subject",
                pattern="sale",
                destination="Promotions\r\nInjected",
            )

    def test_owner_rule_replaces_the_complete_handling_outcome(self) -> None:
        base = Classification(
            destination="Inbox",
            attention=AttentionPolicy.RADAR,
            cleanup=CleanupAction.KEEP,
            confidence=0.9,
            rationale="Model kept it on the radar.",
        )
        rule = RoutingRule(
            name="shop-promotions",
            field="sender_domain",
            pattern=r"^shop\.example$",
            destination="Promotions",
            attention=AttentionPolicy.QUIET,
            cleanup=CleanupAction.UNSUBSCRIBE,
        )

        result = RuleEngine([rule]).apply(mail(), base)

        self.assertEqual(result.destination, "Promotions")
        self.assertIs(result.attention, AttentionPolicy.QUIET)
        self.assertIs(result.cleanup, CleanupAction.UNSUBSCRIBE)
        self.assertEqual(result.notification_confidence, 0.99)
        self.assertEqual(result.confidence, 0.99)


if __name__ == "__main__":
    unittest.main()
