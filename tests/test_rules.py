from __future__ import annotations

import unittest

from mail_agent.models import Category, Classification, MailMessage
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
                destination="Marketing\r\nInjected",
            )

    def test_marketing_correction_clears_stale_importance(self) -> None:
        base = Classification(
            category=Category.IMPORTANT,
            confidence=0.9,
            rationale="Model called it important.",
            destination="Inbox",
            important=True,
        )
        rule = RoutingRule(
            name="shop-marketing",
            field="sender_domain",
            pattern=r"^shop\.example$",
            category=Category.MARKETING,
            destination="Marketing",
        )

        result = RuleEngine([rule]).apply(mail(), base)

        self.assertEqual(result.category, Category.MARKETING)
        self.assertFalse(result.important)
        self.assertEqual(result.confidence, 0.99)


if __name__ == "__main__":
    unittest.main()
