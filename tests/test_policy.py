from __future__ import annotations

import unittest

from mail_agent.models import AttentionPolicy, Classification, CleanupAction
from mail_agent.policy import DecisionPolicy, PolicyConfig


def classification(
    destination: str,
    *,
    attention: AttentionPolicy = AttentionPolicy.QUIET,
    cleanup: CleanupAction = CleanupAction.KEEP,
    confidence: float = 0.9,
    attention_confidence: float | None = None,
    signals: tuple[str, ...] = (),
    source: str = "test",
) -> Classification:
    return Classification(
        destination=destination,
        attention=attention,
        cleanup=cleanup,
        confidence=confidence,
        attention_confidence=attention_confidence,
        rationale="Test decision.",
        signals=signals,
        source=source,
    )


class DecisionPolicyTests(unittest.TestCase):
    def test_shadow_mode_only_proposes_move(self) -> None:
        plan = DecisionPolicy(PolicyConfig(dry_run=True)).plan(
            classification("Promotions")
        )

        self.assertEqual(plan.action, "would-move")
        self.assertEqual(plan.destination, "Promotions")

    def test_inbox_outcome_is_kept(self) -> None:
        plan = DecisionPolicy(PolicyConfig(dry_run=True)).plan(
            classification("Inbox", attention=AttentionPolicy.RADAR)
        )

        self.assertEqual(plan.action, "keep")

    def test_execution_blocks_non_allowlisted_destination(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(dry_run=False, allowed_destinations=frozenset({"Records"}))
        ).plan(classification("Promotions"))

        self.assertEqual(plan.action, "blocked")

    def test_execution_allows_exact_destination(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(dry_run=False, allowed_destinations=frozenset({"Promotions"}))
        ).plan(classification("Promotions"))

        self.assertEqual(plan.action, "move")

    def test_execution_blocks_low_confidence_even_when_allowlisted(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Promotions"}),
                route_threshold=0.85,
            )
        ).plan(classification("Promotions", confidence=0.74))

        self.assertEqual(plan.action, "blocked")
        self.assertIn("confidence", plan.reason)

    def test_execution_blocks_unresolved_model_disagreement_at_any_threshold(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Promotions"}),
                route_threshold=0.1,
            )
        ).plan(
            classification(
                "Promotions",
                confidence=0.99,
                signals=("baseline-route-disagreement",),
                source="ollama+guards",
            )
        )

        self.assertEqual(plan.action, "blocked")
        self.assertIn("disagree", plan.reason)

    def test_explicit_owner_rule_resolves_model_disagreement(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Promotions"}),
            )
        ).plan(
            classification(
                "Promotions",
                confidence=0.99,
                signals=("baseline-route-disagreement", "rule:owner-correction"),
                source="user-rule",
            )
        )

        self.assertEqual(plan.action, "move")

    def test_delete_proposal_stays_in_junk_review_by_default(self) -> None:
        plan = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Junk Review", "Trash"}),
                trash_spam=False,
            )
        ).plan(classification("Junk Review", cleanup=CleanupAction.DELETE))

        self.assertEqual(plan.action, "move")
        self.assertEqual(plan.destination, "Junk Review")
        self.assertIs(plan.cleanup, CleanupAction.DELETE)

    def test_trash_requires_both_setting_and_allowlist(self) -> None:
        policy = DecisionPolicy(
            PolicyConfig(
                dry_run=False,
                allowed_destinations=frozenset({"Trash"}),
                trash_spam=True,
                trash_destination="Trash",
            )
        )

        plan = policy.plan(classification("Junk Review", cleanup=CleanupAction.DELETE))

        self.assertEqual(plan.action, "move")
        self.assertEqual(plan.destination, "Trash")

    def test_notification_requires_attention_policy_and_threshold(self) -> None:
        policy = DecisionPolicy(PolicyConfig(attention_threshold=0.8))

        low = policy.plan(
            classification("Records", attention=AttentionPolicy.ONCE, confidence=0.79)
        )
        high = policy.plan(
            classification("Records", attention=AttentionPolicy.ONCE, confidence=0.8)
        )
        quiet = policy.plan(
            classification("Promotions", attention=AttentionPolicy.QUIET, confidence=1.0)
        )

        self.assertFalse(low.notify)
        self.assertTrue(high.notify)
        self.assertFalse(quiet.notify)

    def test_notification_uses_separate_attention_confidence(self) -> None:
        plan = DecisionPolicy(PolicyConfig(attention_threshold=0.8)).plan(
            classification(
                "Records",
                attention=AttentionPolicy.ONCE,
                confidence=0.74,
                attention_confidence=0.88,
                signals=("baseline-route-disagreement",),
                source="ollama+guards",
            )
        )

        self.assertTrue(plan.notify)


if __name__ == "__main__":
    unittest.main()
