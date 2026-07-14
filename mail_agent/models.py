from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class AttentionPolicy(StrEnum):
    """How Sol should treat the owner's attention for a message."""

    RADAR = "radar"
    ONCE = "once"
    DIGEST = "digest"
    QUIET = "quiet"

    @property
    def label(self) -> str:
        return {
            AttentionPolicy.RADAR: "Keep on radar",
            AttentionPolicy.ONCE: "Tell me once",
            AttentionPolicy.DIGEST: "Digest later",
            AttentionPolicy.QUIET: "File quietly",
        }[self]

    @property
    def notifies_now(self) -> bool:
        return self in {AttentionPolicy.RADAR, AttentionPolicy.ONCE}


class CleanupAction(StrEnum):
    """A proposed retention action; destructive actions remain review-only."""

    KEEP = "keep"
    UNSUBSCRIBE = "unsubscribe"
    DELETE = "delete"

    @property
    def label(self) -> str:
        return {
            CleanupAction.KEEP: "Keep",
            CleanupAction.UNSUBSCRIBE: "Unsubscribe",
            CleanupAction.DELETE: "Delete",
        }[self]


DEFAULT_DESTINATIONS: tuple[str, ...] = (
    "Inbox",
    "Read Later",
    "Records",
    "Social",
    "Promotions",
    "Junk Review",
)


DESTINATION_ATTENTION_DEFAULTS: dict[str, AttentionPolicy] = {
    "Inbox": AttentionPolicy.RADAR,
    "Read Later": AttentionPolicy.DIGEST,
    "Records": AttentionPolicy.ONCE,
    "Social": AttentionPolicy.QUIET,
    "Promotions": AttentionPolicy.QUIET,
    "Junk Review": AttentionPolicy.QUIET,
}


# Used once when opening databases created before the attention model. The
# append-only decision ledger is deliberately not rewritten.
LEGACY_DESTINATION_MAP: dict[str, str] = {
    "Transactions": "Records",
    "Support": "Inbox",
    "Newsletters": "Read Later",
    "Newsletter": "Read Later",
    "Marketing": "Promotions",
    "Socials": "Social",
    "Spam Review": "Junk Review",
    "Security Review": "Junk Review",
    "Important": "Inbox",
}


def default_attention_for(destination: str) -> AttentionPolicy:
    return DESTINATION_ATTENTION_DEFAULTS.get(destination, AttentionPolicy.QUIET)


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
    destination: str
    attention: AttentionPolicy
    cleanup: CleanupAction
    confidence: float
    rationale: str
    notification_summary: str = ""
    attention_confidence: float | None = None
    signals: tuple[str, ...] = ()
    source: str = "heuristic"

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        if self.attention_confidence is not None and not (
            0.0 <= self.attention_confidence <= 1.0
        ):
            raise ValueError("attention confidence must be between 0 and 1")
        if not self.destination.strip():
            raise ValueError("destination must not be empty")

    @property
    def notification_confidence(self) -> float:
        """Confidence in the attention policy, independent of route confidence."""

        return (
            self.confidence
            if self.attention_confidence is None
            else self.attention_confidence
        )


@dataclass(frozen=True, slots=True)
class RoutingPlan:
    action: str
    destination: str | None
    notify: bool
    cleanup: CleanupAction
    reason: str


@dataclass(frozen=True, slots=True)
class ProcessResult:
    database_message_id: int
    classification: Classification
    plan: RoutingPlan
    route_status: str
    notification_status: str
