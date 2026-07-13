from __future__ import annotations

from typing import Protocol

from mail_agent.classifier import Classifier
from mail_agent.db import Database
from mail_agent.models import MailMessage, ProcessResult
from mail_agent.notifications import NoopNotifier, Notifier
from mail_agent.policy import DecisionPolicy


class MessageMover(Protocol):
    def move_message(self, uid: str, destination: str) -> None: ...


class MailTriageService:
    def __init__(
        self,
        *,
        database: Database,
        classifier: Classifier,
        policy: DecisionPolicy,
        notifier: Notifier | None = None,
    ) -> None:
        self.database = database
        self.classifier = classifier
        self.policy = policy
        self.notifier = notifier or NoopNotifier()

    def process(
        self,
        message: MailMessage,
        *,
        mover: MessageMover | None = None,
    ) -> ProcessResult:
        classification = self.classifier.classify(message)
        database_message_id = self.database.save_message(message, classification)
        self.database.record_decision(
            message_id=database_message_id,
            action="classify",
            status="completed",
            destination=classification.destination,
            reason=classification.rationale,
            metadata={
                "category": classification.category.value,
                "confidence": classification.confidence,
                "important": classification.important,
                "importance_confidence": classification.notification_confidence,
                "signals": classification.signals,
                "source": classification.source,
            },
        )

        plan = self.policy.plan(classification)
        if plan.action == "move":
            route_decision_id = self.database.record_decision(
                message_id=database_message_id,
                action=plan.action,
                status="pending",
                destination=plan.destination,
                reason="Mailbox move authorized and pending execution.",
            )
            if mover is None or plan.destination is None:
                route_status = "blocked"
                route_reason = "Execution was allowed by policy but no mailbox mover was supplied."
            else:
                try:
                    mover.move_message(message.uid, plan.destination)
                except Exception as exc:
                    route_status = "failed"
                    route_reason = f"Mailbox move failed: {type(exc).__name__}."
                else:
                    route_status = "executed"
                    route_reason = plan.reason
            self.database.update_decision(
                route_decision_id, status=route_status, reason=route_reason
            )
        elif plan.action == "would-move":
            route_status = "simulated"
            route_reason = plan.reason
        elif plan.action == "blocked":
            route_status = "blocked"
            route_reason = plan.reason
        else:
            route_status = "skipped"
            route_reason = plan.reason

        if plan.action != "move":
            self.database.record_decision(
                message_id=database_message_id,
                action=plan.action,
                status=route_status,
                destination=plan.destination,
                reason=route_reason,
            )

        if plan.notify:
            notification_decision_id = self.database.record_decision(
                message_id=database_message_id,
                action="notify",
                status="pending",
                destination=self.notifier.name,
                reason="Important-mail notification pending delivery.",
            )
            if self.notifier.name == "none":
                notification_status = "disabled"
                notification_reason = (
                    "Message qualified for notification, but no notifier is configured."
                )
            else:
                try:
                    self.notifier.notify(
                        title=f"Important mail: {message.subject or '(no subject)'}",
                        body=(
                            f"From: {message.sender_name or message.sender_email}\n"
                            f"Category: {classification.category.value} "
                            f"({classification.notification_confidence:.0%} "
                            "importance confidence)\n"
                            "Open the local audit trail for the explanation."
                        ),
                    )
                except Exception as exc:
                    notification_status = "failed"
                    notification_reason = f"Notification failed: {type(exc).__name__}."
                else:
                    notification_status = "sent"
                    notification_reason = "Important-mail notification sent."
            self.database.update_decision(
                notification_decision_id,
                status=notification_status,
                reason=notification_reason,
            )
        else:
            notification_status = "not-needed"

        return ProcessResult(
            database_message_id=database_message_id,
            classification=classification,
            plan=plan,
            route_status=route_status,
            notification_status=notification_status,
        )
