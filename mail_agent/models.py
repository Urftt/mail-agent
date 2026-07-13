from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Category(StrEnum):
    IMPORTANT = "important"
    PERSONAL = "personal"
    TRANSACTIONAL = "transactional"
    SUPPORT = "support"
    NEWSLETTER = "newsletter"
    MARKETING = "marketing"
    SPAM = "spam"
    SUSPICIOUS = "suspicious"
    UNKNOWN = "unknown"


CATEGORY_DESTINATIONS: dict[Category, str] = {
    Category.IMPORTANT: "Inbox",
    Category.PERSONAL: "Inbox",
    Category.TRANSACTIONAL: "Transactions",
    Category.SUPPORT: "Support",
    Category.NEWSLETTER: "Newsletters",
    Category.MARKETING: "Marketing",
    Category.SPAM: "Spam Review",
    Category.SUSPICIOUS: "Security Review",
    Category.UNKNOWN: "Inbox",
}


@dataclass(frozen=True, slots=True)
class MailMessage:
    uid: str
    mailbox: str
    message_id: str
    thread_key: str
    sender_email: str
    sender_name: str
    recipients: tuple[str, ...]
    subject: str
    received_at: str
    body_text: str
    body_hash: str
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def sender_domain(self) -> str:
        _, separator, domain = self.sender_email.lower().rpartition("@")
        return domain if separator else ""

    @property
    def preview(self) -> str:
        return " ".join(self.body_text.split())[:500]

    @property
    def list_unsubscribe(self) -> str:
        return self.headers.get("list-unsubscribe", "")


@dataclass(frozen=True, slots=True)
class Classification:
    category: Category
    confidence: float
    rationale: str
    destination: str
    important: bool = False
    importance_confidence: float | None = None
    signals: tuple[str, ...] = ()
    source: str = "heuristic"

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        if self.importance_confidence is not None and not (
            0.0 <= self.importance_confidence <= 1.0
        ):
            raise ValueError("importance confidence must be between 0 and 1")
        if not self.destination.strip():
            raise ValueError("destination must not be empty")

    @property
    def notification_confidence(self) -> float:
        """Confidence in importance, independent of semantic route confidence."""

        return (
            self.confidence
            if self.importance_confidence is None
            else self.importance_confidence
        )


@dataclass(frozen=True, slots=True)
class RoutingPlan:
    action: str
    destination: str | None
    notify: bool
    reason: str


@dataclass(frozen=True, slots=True)
class ProcessResult:
    database_message_id: int
    classification: Classification
    plan: RoutingPlan
    route_status: str
    notification_status: str
