from __future__ import annotations

import unittest

from mail_agent.models import Category, Classification
from mail_agent.policy import DecisionPolicy, PolicyConfig


def classification(
    category: Category,
    destination: str,
    *,
    confidence: float = 0.9,
    important: bool = False,
    importance_confidence: float | None = None,
    signals: tuple[str, ...] = (),
    source: str = "test",
) -> Classification:
    return Classification(
        category=category,
        confidence=confidence,
        rationale="Test decision.",
        destination=destination,
        important=important,
        importance_confidence=importance_confidence,
        signals=signals,
        source=source,
    )


class DecisionPolicyTests(unittest.TestCase):
    def test_shadow_mode_only_proposes_move(self) -> None:
        plan = DecisionPolicy(PolicyConfig(dry_run=True)).plan(
            classification(Category.MARKETING, "Marketing")
        )

        self.assertEqual(plan.action, "would-move")
        self.assertEqual(plan.destination, "Marketing")

    def test_inbox_classification_is_kept(self) -> None:
        plan = DecisionPolicy(PolicyConfig(dry_run=True)).plan(
            classification(Category.PERSONAL, "Inbox")
        )

        self.assertEqual(plan.action, "keep")

    def test_execution_blocks_non_allowlisted_destination(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(dry_run=False, allowed_destinations=frozenset({"Support"}))
        ).plan(classification(Category.MARKETING, "Marketing"))

        self.assertEqual(plan.action, "blocked")

    def test_execution_allows_exact_destination(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(dry_run=False, allowed_destinations=frozenset({"Marketing"}))
        ).plan(classification(Category.MARKETING, "Marketing"))

        self.assertEqual(plan.action, "move")

    def test_execution_blocks_low_confidence_even_when_allowlisted(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Marketing"}),
                route_threshold=0.85,
            )
        ).plan(
            classification(
                Category.MARKETING,
                "Marketing",
                confidence=0.74,
            )
        )

        self.assertEqual(plan.action, "blocked")
        self.assertIn("confidence", plan.reason)

    def test_execution_blocks_unresolved_model_disagreement_at_any_threshold(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Marketing"}),
                route_threshold=0.1,
            )
        ).plan(
            classification(
                Category.MARKETING,
                "Marketing",
                confidence=0.99,
                signals=("baseline-disagreement",),
                source="ollama+guards",
            )
        )

        self.assertEqual(plan.action, "blocked")
        self.assertIn("disagree", plan.reason)

    def test_explicit_owner_rule_resolves_model_disagreement(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Marketing"}),
            )
        ).plan(
            classification(
                Category.MARKETING,
                "Marketing",
                confidence=0.99,
                signals=("baseline-disagreement", "rule:owner-correction"),
                source="user-rule",
            )
        )

        self.assertEqual(plan.action, "move")

    def test_spam_is_reviewed_by_default(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Spam Review", "Trash"}),
                trash_spam=False,
            )
        ).plan(classification(Category.SPAM, "Spam Review"))

        self.assertEqual(plan.action, "move")
        self.assertEqual(plan.destination, "Spam Review")

    def test_trash_requires_both_setting_and_allowlist(self) -> None:
        policy = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Trash"}),
                trash_spam=True,
                trash_destination="Trash",
            )
        )

        plan = policy.plan(classification(Category.SPAM, "Spam Review"))

        self.assertEqual(plan.action, "move")
        self.assertEqual(plan.destination, "Trash")

    def test_notification_requires_importance_and_threshold(self) -> None:
        policy = DecisionPolicy(PolicyConfig(important_threshold=0.8))

        low = policy.plan(
            classification(Category.IMPORTANT, "Inbox", confidence=0.79, important=True)
        )
        high = policy.plan(
            classification(Category.IMPORTANT, "Inbox", confidence=0.8, important=True)
        )

        self.assertFalse(low.notify)
        self.assertTrue(high.notify)

    def test_notification_uses_separate_importance_confidence(self) -> None:
        plan = DecisionPolicy(PolicyConfig(important_threshold=0.8)).plan(
            classification(
                Category.TRANSACTIONAL,
                "Transactions",
                confidence=0.74,
                important=True,
                importance_confidence=0.88,
                signals=("baseline-disagreement",),
                source="ollama+guards",
            )
        )

        self.assertTrue(plan.notify)


if __name__ == "__main__":
    unittest.main()
