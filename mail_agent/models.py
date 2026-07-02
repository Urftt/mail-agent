"""Core datatypes shared across the agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Category(StrEnum):
    PERSONAL = "personal"  # a human wrote this to you
    WORK = "work"  # professional correspondence
    ACCOUNT = "account"  # security alerts, 2FA, password resets, ToS changes
    TRANSACTIONAL = "transactional"  # receipts, orders, shipping, bookings, invoices
    NEWSLETTER = "newsletter"  # content you (probably) subscribed to
    MARKETING = "marketing"  # promotions, sales, product announcements
    JUNK = "junk"  # spam, scams, phishing, cold outreach


@dataclass
class EmailMessage:
    folder: str
    uid: int
    message_id: str
    sender: str  # bare address, lowercased
    sender_name: str
    subject: str
    date: str
    body_text: str
    list_unsubscribe: str | None = None
    list_unsubscribe_post: str | None = None

    @property
    def ref(self) -> str:
        """Stable-ish human-readable reference for logs."""
        return self.message_id or f"{self.folder}:{self.uid}"


@dataclass
class Classification:
    category: Category
    urgent: bool
    confidence: float
    reason: str
    source: str = "llm"  # "llm" | "correction"


@dataclass
class ProposedAction:
    kind: str  # "label" | "notify" | "queue_delete" | "queue_unsubscribe"
    detail: dict = field(default_factory=dict)

    def describe(self) -> str:
        match self.kind:
            case "label":
                return f"label {self.detail['label']}"
            case "notify":
                return f"notify ({self.detail.get('priority', 'default')})"
            case "queue_delete":
                return "queue delete"
            case "queue_unsubscribe":
                return "queue unsubscribe (one-click)"
        return self.kind
