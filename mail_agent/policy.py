from __future__ import annotations

from dataclasses import dataclass

from mail_agent.models import Classification, CleanupAction, RoutingPlan


@dataclass(frozen=True, slots=True)
class PolicyConfig:
    dry_run: bool = True
    allowed_destinations: frozenset[str] = frozenset()
    attention_threshold: float = 0.78
    route_threshold: float = 0.85
    trash_spam: bool = False
    trash_destination: str = "Trash"


class DecisionPolicy:
    def __init__(self, config: PolicyConfig) -> None:
        self.config = config

    def plan(self, classification: Classification) -> RoutingPlan:
        destination = classification.destination
        notify = classification.attention.notifies_now and (
            classification.notification_confidence
            >= self.config.attention_threshold
        )
        unresolved_model_disagreement = (
            "baseline-route-disagreement" in classification.signals
            and classification.source != "user-rule"
        )

        if classification.cleanup is CleanupAction.DELETE and self.config.trash_spam:
            destination = self.config.trash_destination

        if destination == "Inbox":
            action = "keep"
            reason = "Classification policy keeps this message in Inbox."
        elif self.config.dry_run:
            action = "would-move"
            reason = "Shadow mode: route was planned but no mailbox mutation was allowed."
        elif unresolved_model_disagreement:
            action = "blocked"
            reason = "Model and deterministic baseline disagree; owner rule required."
        elif classification.confidence < self.config.route_threshold:
            action = "blocked"
            reason = "Classification confidence is below the mailbox-mutation threshold."
        elif destination not in self.config.allowed_destinations:
            action = "blocked"
            reason = "Destination is not in the explicit mutation allowlist."
        else:
            action = "move"
            reason = "Destination is explicitly allowlisted for mailbox mutation."

        return RoutingPlan(
            action=action,
            destination=destination,
            notify=notify,
            cleanup=classification.cleanup,
            reason=reason,
        )
