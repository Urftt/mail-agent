from __future__ import annotations

import re
from dataclasses import dataclass, replace

from mail_agent.models import Category, Classification, MailMessage


@dataclass(frozen=True, slots=True)
class RoutingRule:
    name: str
    field: str
    pattern: str
    destination: str
    category: Category | None = None
    priority: int = 100
    rule_id: int | None = None
    enabled: bool = True

    def __post_init__(self) -> None:
        allowed_fields = {"sender_email", "sender_domain", "subject", "body"}
        if self.field not in allowed_fields and not self.field.startswith("header:"):
            raise ValueError(f"unsupported rule field: {self.field}")
        if len(self.pattern) > 500:
            raise ValueError("routing-rule regex must not exceed 500 characters")
        try:
            re.compile(self.pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"invalid regex in rule {self.name!r}: {exc}") from exc
        if (
            not self.destination.strip()
            or len(self.destination) > 255
            or any(character in self.destination for character in ("\x00", "\r", "\n"))
        ):
            raise ValueError("routing destination is empty, too long, or contains controls")

    def value_from(self, message: MailMessage) -> str:
        if self.field == "sender_email":
            return message.sender_email
        if self.field == "sender_domain":
            return message.sender_domain
        if self.field == "subject":
            return message.subject[:2_000]
        if self.field == "body":
            return message.body_text[:8_000]
        if self.field.startswith("header:"):
            return message.headers.get(self.field.partition(":")[2].casefold(), "")[:8_000]
        raise ValueError(f"unsupported rule field: {self.field}")

    def matches(self, message: MailMessage) -> bool:
        if not self.enabled:
            return False
        return re.search(self.pattern, self.value_from(message), re.IGNORECASE) is not None


class RuleEngine:
    def __init__(self, rules: list[RoutingRule] | tuple[RoutingRule, ...] = ()) -> None:
        self.rules = tuple(sorted(rules, key=lambda rule: (rule.priority, rule.name)))

    def apply(self, message: MailMessage, base: Classification) -> Classification:
        for rule in self.rules:
            if rule.matches(message):
                category = rule.category or base.category
                important = base.important
                importance_confidence = base.importance_confidence
                if category in {Category.MARKETING, Category.NEWSLETTER, Category.SPAM}:
                    important = False
                    importance_confidence = 0.99
                elif category in {Category.IMPORTANT, Category.SUSPICIOUS}:
                    important = True
                    importance_confidence = 0.99
                return replace(
                    base,
                    category=category,
                    destination=rule.destination,
                    important=important,
                    importance_confidence=importance_confidence,
                    confidence=max(base.confidence, 0.99),
                    rationale=f"Matched user routing rule '{rule.name}'.",
                    signals=(*base.signals, f"rule:{rule.name}"),
                    source="user-rule",
                )
        return base
